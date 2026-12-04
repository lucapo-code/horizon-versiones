// Cinetica minima de Create: el motor creativo mueve ejes y engranajes pequenos.
//
// El servidor calcula la velocidad (RPM con signo) de cada eje/engranaje buscando, por la red de piezas
// conectadas, un motor creativo, y la guarda en el `nbt` de su entidad de bloque (se sincroniza a los
// clientes). El cliente dibuja la pieza giratoria (`create:shaft_rotor` / `create:cogwheel_rotor`, bloques
// ocultos con los modelos originales); el bloque en si no se dibuja.
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicU32, Ordering};

use horizon_client::mod_api::{
    BlockEntityDraw, BlockStateId, Compound, Host, ModBlockEntity, Tag,
};

const SHAFT: &str = "create:shaft";
const COG: &str = "create:cogwheel";
const MOTOR: &str = "create:creative_motor";
/// Velocidad del motor creativo (RPM).
const MOTOR_RPM: i32 = 32;
/// Piezas como maximo en una red al buscar el motor.
const MAX_NODES: usize = 512;
/// Cada pieza revisa su red una vez cada tantas llamadas (se reparte sola).
const SCAN_EVERY: u32 = 20;

static CALLS: AtomicU32 = AtomicU32::new(0);

fn ours(block: &str) -> bool {
    block == SHAFT || block == COG
}

/// Tienen entidad de bloque (para dibujar lo que gira): ejes, engranajes y el motor creativo.
fn has_entity(block: &str) -> bool {
    ours(block) || block == MOTOR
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

/// Ejes y engranajes tienen entidad de bloque (guarda su velocidad).
pub fn entity(block: &str, entity: &mut Option<(String, Compound)>) {
    if entity.is_none() && has_entity(block) {
        *entity = Some((block.to_string(), Compound::new()));
    }
}

pub fn ticks(block: &str, ticks: &mut bool) {
    if has_entity(block) {
        *ticks = true;
    }
}

/// Servidor: de vez en cuando recalcula la velocidad y la envia a los clientes si cambio.
pub fn tick(host: &mut dyn Host, pos: [i32; 3], entity: &mut ModBlockEntity) {
    if !ours(&entity.id) {
        return;
    }
    let call = CALLS.fetch_add(1, Ordering::Relaxed);
    let salt = (pos[0].wrapping_mul(73856093)
        ^ pos[1].wrapping_mul(19349663)
        ^ pos[2].wrapping_mul(83492791)) as u32;
    if call.wrapping_add(salt) % SCAN_EVERY != 0 {
        return;
    }
    let speed = speed_at(&*host, pos);
    if speed != stored_speed(&entity.nbt) {
        entity.nbt.insert("speed".into(), Tag::Int(speed));
        host.block_entity_sync(pos);
    }
}

/// Lo que reciben los clientes: la velocidad.
pub fn update_tag(entity: &ModBlockEntity, tag: &mut Option<Compound>) {
    if tag.is_some() || !has_entity(&entity.id) {
        return;
    }
    let speed = if entity.id == MOTOR {
        MOTOR_RPM
    } else {
        stored_speed(&entity.nbt)
    };
    let mut out = Compound::new();
    out.insert("speed".into(), Tag::Int(speed));
    *tag = Some(out);
}

/// Cliente: dibuja la pieza giratoria (el bloque en si es invisible).
pub fn submit(
    host: &dyn Host,
    block: &str,
    state: BlockStateId,
    entity: &ModBlockEntity,
    draw: &mut BlockEntityDraw,
) {
    if block == MOTOR {
        // El eje corto del motor creativo gira (el cuerpo no): el bloque oculto
        // `creative_motor_rotor` usa el medio eje original, orientado como el motor.
        let facing = host
            .block_state_property(state, "facing")
            .unwrap_or("south")
            .to_string();
        let about = match facing.as_str() {
            "east" | "west" => [1.0, 0.0, 0.0],
            "up" | "down" => [0.0, 1.0, 0.0],
            _ => [0.0, 0.0, 1.0],
        };
        let ticks = draw.game_time.rem_euclid(1200) as f32 + draw.partial;
        let angle = MOTOR_RPM as f32 * 6.0 * ticks / 20.0;
        draw.push();
        draw.rotate_about(about, angle, [0.5, 0.5, 0.5]);
        host.draw_block(draw, "create:creative_motor_rotor", &[("facing", facing.as_str())]);
        draw.pop();
        return;
    }
    let rotor = match block {
        SHAFT => "create:shaft_rotor",
        COG => "create:cogwheel_rotor",
        _ => return,
    };
    let axis = host
        .block_state_property(state, "axis")
        .unwrap_or("y")
        .to_string();
    let rpm = stored_speed(&entity.nbt);
    // RPM * 360 / 60 grados por segundo / 20 ticks; el periodo de 1200 ticks hace que el giro
    // empalme sin salto para cualquier RPM entero.
    let ticks = draw.game_time.rem_euclid(1200) as f32 + draw.partial;
    let angle = rpm as f32 * 6.0 * ticks / 20.0;
    let about = match axis.as_str() {
        "x" => [1.0, 0.0, 0.0],
        "z" => [0.0, 0.0, 1.0],
        _ => [0.0, 1.0, 0.0],
    };
    draw.push();
    draw.rotate_about(about, angle, [0.5, 0.5, 0.5]);
    host.draw_block(draw, rotor, &[("axis", axis.as_str())]);
    draw.pop();
}
