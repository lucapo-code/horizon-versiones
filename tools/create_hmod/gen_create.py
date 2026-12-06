#!/usr/bin/env python3
"""Genera el mod de contenido `create` (.hmod, API 0.2) a partir del jar oficial de Create 1.21.1 (MIT en codigo).

Uso: gen_create.py <create.jar> <carpeta_salida>

Lee del jar SOLO la estructura (nombres de bloques e items, propiedades de estado de cada blockstate) y escribe
declaraciones de registro. Las texturas, modelos y sonidos (All Rights Reserved) NO se copian: el manifiesto los
descarga en el dispositivo desde Modrinth ([assets.fetch], comprobado por SHA-512).

Alcance: bloques e items, red cinetica y las maquinas que Starling 26.3 implementa de forma nativa. Los menus y
contraptions que el motor aun no implementa conservan su bloque y modelo, pero no su logica completa.
"""
import json, os, re, sys, zipfile, hashlib, itertools

NAME_OK = re.compile(r"^[a-z0-9_]+$")
NS = "create"
MAX_STATES = 1 << 20


def jload(raw):
    s = raw.decode("utf8", "replace").lstrip("\ufeff")
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        s = re.sub(r"(?m)^\s*//.*$", "", s)
        return json.loads(s)


# Modelos de vanilla que llenan el bloque entero (los demas no: el bloque no debe tapar a sus vecinos).
VANILLA_FULL = {
    "block/cube", "block/cube_all", "block/cube_column", "block/cube_column_horizontal",
    "block/cube_bottom_top", "block/cube_mirrored", "block/cube_mirrored_all", "block/cube_top",
    "block/orientable", "block/orientable_with_bottom", "block/cube_directional",
}


def full_model(z, ref, depth=0):
    """True si el modelo `ref` llena el cubo entero (caras de los vecinos tapadas de verdad)."""
    if depth > 8 or not isinstance(ref, str):
        return False
    ns, _, path = ref.partition(":") if ":" in ref else ("minecraft", "", ref)
    if ns != NS:
        return path in VANILLA_FULL
    try:
        m = jload(z.read(f"assets/{NS}/models/{path}.json"))
    except Exception:
        return False
    elements = m.get("elements")
    if elements:
        return any(e.get("from") == [0, 0, 0] and e.get("to") == [16, 16, 16]
                   and len(e.get("faces", {})) == 6 and "rotation" not in e for e in elements)
    return full_model(z, m.get("parent"), depth + 1)


def is_full_block(z, name):
    """El modelo por defecto del blockstate llena el cubo? (multipart, modelos raros: no)."""
    try:
        spec = jload(z.read(f"assets/{NS}/blockstates/{name}.json"))
        variants = spec.get("variants")
        if not variants:
            return False
        v = next(iter(variants.values()))
        if isinstance(v, list):
            v = v[0]
        return full_model(z, v.get("model"))
    except Exception:
        return False


WOOD = ("water_wheel", "windmill", "hand_crank", "crate", "scaffold", "wood", "oak", "spruce", "birch",
        "jungle", "acacia", "dark_oak", "mangrove", "cherry", "bamboo", "crimson", "warped", "belt", "table_cloth",
        "cuckoo", "bearing")
METAL = ("brass", "copper", "zinc", "iron", "netherite", "industrial", "steel", "gold")
GLASSY = ("glass", "window")


def sound_for(name):
    """Bloque de vanilla cuyo sonido se parece al del bloque de Create (sin esto, la plantilla glass suena a cristal)."""
    if any(k in name for k in GLASSY):
        return "minecraft:glass"
    if any(k in name for k in METAL):
        return "minecraft:iron_block"
    if any(k in name for k in WOOD):
        return "minecraft:oak_planks"
    return "minecraft:stone"


# Partes que Starling todavia no anima: se dibujan quietas con la orientacion del bloque. Las que aparecen en
# KINETIC se excluyen automaticamente porque el renderizador cinetico dibuja sus modelos giratorios.
STATIC_PARTS = {
    "mechanical_pump": ["mechanical_pump/cog"],
    "flywheel": ["flywheel/flywheel"],
    "mechanical_harvester": ["mechanical_harvester/blade"],
    "mechanical_roller": ["mechanical_roller/wheel", "mechanical_roller/frame"],
    "rope_pulley": ["rope_pulley/rope_coil"],
    "hose_pulley": ["hose_pulley/hose_coil"],
    "elevator_pulley": ["elevator_pulley/rope_coil"],
}

# Create's stress values (Create 6.0.10, AllBlocks.java). `stress` and `capacity` are per RPM.
# Model names follow Starling's Kinetic declaration and are resolved from the fetched Create jar.
KINETIC = {
    "shaft": {"part": "shaft", "spins": True},
    "cogwheel": {"part": "cogwheel", "spins": True},
    "large_cogwheel": {"part": "large_cogwheel", "spins": True},
    "gearbox": {"part": "gearbox", "half": "create:block/shaft_half"},
    "creative_motor": {"part": "motor", "rpm": 32, "half": "create:block/shaft_half", "capacity": 16384},
    "hand_crank": {"part": "crank", "rpm": 32, "extra": "create:block/hand_crank/handle",
                   "extra_facing": "north", "capacity": 8},
    "mechanical_drill": {"part": "drill", "spins": True, "stress": 4},
    "crushing_wheel": {"part": "crushing_wheel", "spins": True, "stress": 8},
    "millstone": {"part": "millstone", "spins": True, "stress": 4},
    "mechanical_press": {"part": "press", "head": "create:block/mechanical_press/head", "stress": 8},
    "mechanical_mixer": {"part": "mixer", "head": "create:block/mechanical_mixer/head",
                         "pole": "create:block/mechanical_mixer/pole", "stress": 4},
    "encased_fan": {"part": "fan", "spins": True, "stress": 2},
    "water_wheel": {"part": "water_wheel", "spins": True, "capacity": 32},
    "large_water_wheel": {"part": "water_wheel", "spins": True, "capacity": 128},
    "clutch": {"part": "clutch"},
    "gearshift": {"part": "gearshift"},
    "belt": {"part": "belt", "models": [
        "create:block/belt/start", "create:block/belt/middle", "create:block/belt/end",
        "create:block/belt/start_bottom", "create:block/belt/middle_bottom", "create:block/belt/end_bottom",
        "create:block/belt/diagonal_start", "create:block/belt/diagonal_middle", "create:block/belt/diagonal_end",
        "create:block/belt_pulley"]},
    "mechanical_saw": {"part": "saw", "models": [
        "create:block/mechanical_saw/blade_horizontal_inactive",
        "create:block/mechanical_saw/blade_horizontal_active",
        "create:block/mechanical_saw/blade_horizontal_reversed",
        "create:block/mechanical_saw/blade_vertical_inactive",
        "create:block/mechanical_saw/blade_vertical_active",
        "create:block/mechanical_saw/blade_vertical_reversed"], "stress": 4},
    "mechanical_bearing": {"part": "bearing", "models": ["create:block/bearing/top"], "stress": 4},
    "windmill_bearing": {"part": "bearing", "models": ["create:block/bearing/top_wooden"], "capacity": 512},
    "mechanical_arm": {"part": "arm", "models": [
        "create:block/mechanical_arm/base", "create:block/mechanical_arm/lower_body",
        "create:block/mechanical_arm/upper_body", "create:block/mechanical_arm/claw_base",
        "create:block/mechanical_arm/upper_claw_grip", "create:block/mechanical_arm/lower_claw_grip"], "stress": 2},
}

MACHINES = {
    "depot": "depot",
    "basin": "basin",
    "belt": "belt",
    "blaze_burner": "burner",
    "andesite_funnel": "funnel", "brass_funnel": "funnel",
    "andesite_belt_funnel": "funnel", "brass_belt_funnel": "funnel",
    "chute": "chute", "smart_chute": "chute",
}

BURNER_MODELS = [
    "create:block/blaze_burner/blaze/inert", "create:block/blaze_burner/blaze/idle",
    "create:block/blaze_burner/blaze/active", "create:block/blaze_burner/blaze/super",
    "create:block/blaze_burner/blaze/super_active", "create:block/blaze_burner/rods_small",
    "create:block/blaze_burner/rods_large", "create:block/blaze_burner/superheated_rods_small",
    "create:block/blaze_burner/superheated_rods_large", "create:block/blaze_burner/flame",
]


def with_static_parts(z, names, name, spec):
    """Blockstate `variants` -> `multipart`: modelo base y partes quietas que Starling aun no anima."""
    variants = spec.get("variants")
    if not variants or "multipart" in spec:
        return None
    parts = []
    for key, v in variants.items():
        if isinstance(v, list):
            v = v[0]
        model = v.get("model", "")
        rot = {k: v[k] for k in ("x", "y") if k in v}
        when = {}
        if key:
            for kv in key.split(","):
                k, _, val = kv.partition("=")
                when[k] = val
        extra = [part for part in STATIC_PARTS[name]
                 if f"assets/{NS}/models/block/{part}.json" in names]
        for m in [model] + [f"{NS}:block/{e}" for e in extra]:
            part = {"apply": {"model": m, **rot}}
            if when:
                part["when"] = dict(when)
            parts.append(part)
    return {"multipart": parts}


def collect(spec, props):
    """Reune propiedades y valores vistos en un blockstate (variants o multipart)."""
    if "variants" in spec:
        for key in spec["variants"]:
            if not key:
                continue
            for pair in key.split(","):
                k, _, v = pair.partition("=")
                props.setdefault(k, set()).add(v)
    for part in spec.get("multipart", []):
        when = part.get("when")
        stack = [when] if when else []
        while stack:
            w = stack.pop()
            if not isinstance(w, dict):
                continue
            for k, v in w.items():
                if k in ("OR", "AND"):
                    stack.extend(v)
                else:
                    for val in str(v).split("|"):
                        props.setdefault(k, set()).add(val.lstrip("!"))


def declare(props):
    sp, default, n = {}, {}, 1
    for k in sorted(props):
        vals = props[k]
        if not NAME_OK.match(k) or not all(NAME_OK.match(v) for v in vals):
            return None
        if vals <= {"true", "false"}:
            sp[k] = {"type": "boolean"}
            default[k] = "false"
            n *= 2
        else:
            ordered = sorted(vals, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0, x))
            sp[k] = {"type": "enum", "values": ordered}
            default[k] = ordered[0]
            n *= len(ordered)
    if n > MAX_STATES:
        return None
    return sp, default


def main(jar, out):
    z = zipfile.ZipFile(jar)
    names = z.namelist()
    states = sorted(n for n in names if re.fullmatch(rf"assets/{NS}/blockstates/[^/]+\.json", n))
    item_models = {n.rsplit("/", 1)[1][:-5] for n in names if re.fullmatch(rf"assets/{NS}/models/item/[^/]+\.json", n)}
    en = {}
    try:
        en = jload(z.read(f"assets/{NS}/lang/en_us.json"))
    except KeyError:
        pass

    blocks, skipped = [], []
    for path in states:
        name = path.rsplit("/", 1)[1][:-5]
        if not NAME_OK.match(name):
            skipped.append((name, "nombre")); continue
        props = {}
        try:
            collect(jload(z.read(path)), props)
        except Exception as e:
            skipped.append((name, f"blockstate: {e}")); continue
        d = declare(props)
        if d is None:
            skipped.append((name, "propiedades")); continue
        blocks.append((name, d))
    block_names = {b for b, _ in blocks}
    items = sorted(i for i in item_models if i not in block_names and NAME_OK.match(i))

    def w(rel, data):
        p = os.path.join(out, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump(data, f, indent=1) if not isinstance(data, str) else f.write(data)

    for name, (sp, default) in blocks:
        has_item = name in item_models
        # Un bloque que no llena el cubo no usa una plantilla opaca: taparia las caras de los vecinos
        # (el bloque de abajo se veria invisible).
        template = "minecraft:stone" if is_full_block(z, name) else "minecraft:glass"
        b = {"template": template, "properties": {"hardness": 2.0, "sounds": sound_for(name)}, "item": has_item}
        if sp:
            b["state_properties"] = sp
            b["default_state"] = default
        if name in KINETIC:
            b["kinetic"] = KINETIC[name]
            if KINETIC[name].get("spins"):
                b["properties"]["render_shape"] = "ENTITYBLOCK_ANIMATED"
        if name in MACHINES:
            b["machine"] = MACHINES[name]
        if name == "blaze_burner":
            b["models"] = BURNER_MODELS
        w(f"data/{NS}/horizon/block/{name}.json", b)
        if has_item:
            w(f"data/{NS}/loot_table/blocks/{name}.json", {
                "type": "minecraft:block",
                "pools": [{"condition": {"type": "minecraft:survives_explosion"},
                           "entries": [{"type": "minecraft:item", "name": f"{NS}:{name}"}], "rolls": 1}],
                "random_sequence": f"{NS}:blocks/{name}"})
    for name in items:
        w(f"data/{NS}/horizon/item/{name}.json", {"template": "minecraft:stick"})
    w("data/minecraft/tags/block/mineable/pickaxe.json", {"values": [f"{NS}:{b}" for b in sorted(block_names)]})

    # Partes de maquinas que el motor aun no anima: modelos quietos de respaldo.
    for name in STATIC_PARTS:
        if name not in block_names:
            continue
        try:
            spec = with_static_parts(z, set(names), name, jload(z.read(f"assets/{NS}/blockstates/{name}.json")))
        except Exception as e:
            print("sin partes:", name, e)
            continue
        if spec:
            w(f"assets/{NS}/blockstates/{name}.json", spec)

    tab_items = [f"{NS}:{b}" for b, _ in blocks if b in item_models] + [f"{NS}:{i}" for i in items]
    icon = f"{NS}:andesite_alloy" if "andesite_alloy" in items else tab_items[0]
    w(f"data/{NS}/horizon/creative_tab/create.json", {"title": "Create", "icon": icon, "items": tab_items})

    sha = hashlib.sha512(open(jar, "rb").read()).hexdigest()
    size = os.path.getsize(jar)
    manifest = f'''id = "{NS}"
name = "Create (contenido)"
version = "0.3.0"
description = "Create 6.0.10 para Horizon 26.3: red cinetica, fuentes, maquinas y bloques de contenido."
authors = ["Creators of Create (codigo MIT)"]
api = "0.2"
side = "both"
capabilities = ["registries"]

[assets.fetch]
modrinth = "create"
version = "6.0.10+mc1.21.1"
file = "create-1.21.1-6.0.10.jar"
size = {size}
sha512 = "{sha}"
take = ["assets/{NS}/"]
'''
    w("horizon-mod.toml", manifest)
    print(json.dumps({"bloques": len(blocks), "items": len(items), "omitidos": len(skipped),
                      "con_propiedades": sum(1 for _, (sp, _) in blocks if sp),
                      "cineticos": sum(1 for n in KINETIC if n in block_names),
                      "maquinas": sum(1 for n in MACHINES if n in block_names),
                      "sha512": sha[:16], "size": size}))
    for n, why in skipped[:15]:
        print("omitido", n, why)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
