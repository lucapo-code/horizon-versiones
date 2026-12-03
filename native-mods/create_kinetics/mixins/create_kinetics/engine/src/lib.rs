//! Cinetica minima de Create para Horizon: el motor creativo mueve ejes y engranajes pequenos.
//!
//! * El servidor calcula la velocidad (RPM con signo) de cada eje/engranaje buscando, por la red de
//!   piezas conectadas, un motor creativo; la guarda en el `nbt` de la entidad de bloque y la sincroniza.
//! * El cliente dibuja la pieza giratoria (`create:shaft_rotor` / `create:cogwheel_rotor`, bloques ocultos
//!   que usan los modelos originales) con una rotacion segun la velocidad. El bloque en si no se dibuja.
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicU32, Ordering};

use horizon_client::mod_api::{
    BlockEntityEvent, BlockEntitySubmitEvent, BlockEntityTickEvent, BlockEntityTicksEvent,
    BlockEntityUpdateTagEvent, Compound, Hooks, Host, Tag,
};

const SHAFT: &str = "create:shaft";
const COG: &str = "create:cogwheel";
const MOTOR: &str = "create:creative_motor";
/// Velocidad del motor creativo (RPM).
const MOTOR_RPM: i32 = 32;
/// Piezas como maximo en una red al buscar el motor.
const MAX_NODES: usize = 512;
/// Cada pieza revisa su red una vez cada tantas llamadas (se reparte solo).
const SCAN_EVERY: u32 = 20;

static CALLS: AtomicU32 = AtomicU32::new(0);

pub fn hooks() -> Box<dyn Hooks> {
    Box::new(Mod)
}

struct Mod;

fn ours(block: &str) -> bool {
    block == SHAFT || block == COG
}

fn direction(name: &str) -> Option<[i32; 3]> {
    match name {
        "north" => Some([0, 0, -1]),
        "south" => Some([0, 0, 1]),
        "east" => Some([1, 0, 0]),
        "west" => Some([-1, 0, 0]),
        "up" => Some([0, 1, 0]),
        "down" => Some([0, -1, 0]),
        _ => None,
    }
}

fn axis_dirs(axis: &str) -> [[i32; 3]; 2] {
    match axis {
        "x" => [[1, 0, 0], [-1, 0, 0]],
        "z" => [[0, 0, 1], [0, 0, -1]],
        _ => [[0, 1, 0], [0, -1, 0]],
    }
}

/// Las 4 direcciones perpendiculares al eje (donde un engranaje engrana con otro).
fn side_dirs(axis: &str) -> [[i32; 3]; 4] {
    match axis {
        "x" => [[0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]],
        "z" => [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]],
        _ => [[1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]],
    }
}

fn add(a: [i32; 3], b: [i32; 3]) -> [i32; 3] {
    [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}

/// Velocidad con signo de la pieza en `start`: la del motor al que llega por la red, 0 si no llega a
/// ninguno o si la red se traba (engranajes en un anillo impar).
fn speed_at(host: &dyn Host, start: [i32; 3]) -> i32 {
    let mut sign: HashMap<[i32; 3], i32> = HashMap::new();
    let mut queue = VecDeque::new();
    sign.insert(start, 1);
    queue.push_back(start);
    let mut motor_sign: Option<i32> = None;
    while let Some(pos) = queue.pop_front() {
        if sign.len() > MAX_NODES {
            break;
        }
        let s = sign[&pos];
        let id = host.block(pos);
        if !ours(&id) {
            continue;
        }
        let Some(axis) = host.block_property(pos, "axis") else {
            continue;
        };
        // Along the axis: shafts and cogwheels of the same axis keep the direction; a motor
        // whose output points at this piece drives it.
        for d in axis_dirs(&axis) {
            let n = add(pos, d);
            let nid = host.block(n);
            if ours(&nid) {
                if host.block_property(n, "axis").as_deref() == Some(axis.as_str()) {
                    match sign.get(&n) {
                        Some(&prev) if prev != s => return 0,
                        Some(_) => {}
                        None => {
                            sign.insert(n, s);
                            queue.push_back(n);
                        }
                    }
                }
            } else if nid == MOTOR {
                let faces = host
                    .block_property(n, "facing")
                    .and_then(|f| direction(&f))
                    .map(|f| add(n, f) == pos)
                    .unwrap_or(false);
                if faces {
                    match motor_sign {
                        Some(prev) if prev != s => return 0,
                        _ => motor_sign = Some(s),
                    }
                }
            }
        }
        // A cogwheel also meshes with cogwheels beside it: the direction flips.
        if id == COG {
            for d in side_dirs(&axis) {
                let n = add(pos, d);
                if host.block(n) == COG
                    && host.block_property(n, "axis").as_deref() == Some(axis.as_str())
                {
                    match sign.get(&n) {
                        Some(&prev) if prev != -s => return 0,
                        Some(_) => {}
                        None => {
                            sign.insert(n, -s);
                            queue.push_back(n);
                        }
                    }
                }
            }
        }
    }
    motor_sign.map_or(0, |s| s * MOTOR_RPM)
}

fn stored_speed(nbt: &Compound) -> i32 {
    match nbt.get(&"speed".into()) {
        Some(Tag::Int(n)) => *n,
        _ => 0,
    }
}

impl Hooks for Mod {
    /// Ejes y engranajes tienen entidad de bloque (guarda su velocidad).
    fn block_entity(
        &self,
        _host: &mut dyn Host,
        event: &mut BlockEntityEvent<'_>,
    ) -> Option<(String, Compound)> {
        ours(event.block).then(|| (event.block.to_string(), Compound::new()))
    }

    fn block_entity_ticks(&self, _host: &dyn Host, event: &mut BlockEntityTicksEvent<'_>) {
        if ours(event.block) {
            event.ticks = true;
        }
    }

    /// Servidor: de vez en cuando recalcula la velocidad y la envia a los clientes si cambio.
    fn block_entity_tick(&self, host: &mut dyn Host, event: &mut BlockEntityTickEvent<'_>) {
        if !ours(&event.entity.id) {
            return;
        }
        let call = CALLS.fetch_add(1, Ordering::Relaxed);
        let salt = (event.pos[0].wrapping_mul(73856093)
            ^ event.pos[1].wrapping_mul(19349663)
            ^ event.pos[2].wrapping_mul(83492791)) as u32;
        if call.wrapping_add(salt) % SCAN_EVERY != 0 {
            return;
        }
        let speed = speed_at(&*host, event.pos);
        if speed != stored_speed(&event.entity.nbt) {
            event.entity.nbt.insert("speed".into(), Tag::Int(speed));
            host.block_entity_sync(event.pos);
        }
    }

    /// Lo que reciben los clientes: la velocidad.
    fn block_entity_update_tag(&self, event: &mut BlockEntityUpdateTagEvent<'_>) -> Option<Compound> {
        if !ours(&event.entity.id) {
            return None;
        }
        let mut tag = Compound::new();
        tag.insert("speed".into(), Tag::Int(stored_speed(&event.entity.nbt)));
        Some(tag)
    }

    /// Cliente: dibuja la pieza giratoria (el bloque en si es invisible).
    fn block_entity_submit(&self, host: &dyn Host, event: &mut BlockEntitySubmitEvent<'_>) {
        let rotor = match event.block {
            SHAFT => "create:shaft_rotor",
            COG => "create:cogwheel_rotor",
            _ => return,
        };
        let axis = host
            .block_state_property(event.state, "axis")
            .unwrap_or("y")
            .to_string();
        let rpm = stored_speed(&event.entity.nbt);
        // RPM * 360 / 60 grados por segundo / 20 ticks; el periodo de 1200 ticks hace
        // que el giro empalme sin salto para cualquier RPM entero.
        let ticks = (event.draw.game_time.rem_euclid(1200)) as f32 + event.draw.partial;
        let angle = rpm as f32 * 6.0 * ticks / 20.0;
        let about = match axis.as_str() {
            "x" => [1.0, 0.0, 0.0],
            "z" => [0.0, 0.0, 1.0],
            _ => [0.0, 1.0, 0.0],
        };
        let draw = &mut *event.draw;
        draw.push();
        draw.rotate_about(about, angle, [0.5, 0.5, 0.5]);
        host.draw_block(draw, rotor, &[("axis", axis.as_str())]);
        draw.pop();
    }
}
