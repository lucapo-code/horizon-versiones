#!/usr/bin/env python3
"""Genera el mod de contenido `create` (.hmod, API 0.2) a partir del jar oficial de Create 1.21.1 (MIT en codigo).

Uso: gen_create.py <create.jar> <carpeta_salida>

Lee del jar SOLO la estructura (nombres de bloques e items, propiedades de estado de cada blockstate) y escribe
declaraciones de registro. Las texturas, modelos y sonidos (All Rights Reserved) NO se copian: el manifiesto los
descarga en el dispositivo desde Modrinth ([assets.fetch], comprobado por SHA-512).

Alcance: contenido ESTATICO (bloques e items colocables/obtenibles). La cinetica, las maquinas y los menus de Create
necesitan mods nativos (.hnmod) y la API de entidades de bloque (0.4) de Horizon, que todavia no existe.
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
        b = {"template": template, "properties": {"hardness": 2.0}, "item": has_item}
        if sp:
            b["state_properties"] = sp
            b["default_state"] = default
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

    # --- Cinetica: ejes y engranajes los dibuja el mod nativo create_kinetics (pieza giratoria). ---
    # El bloque en si no se dibuja (modelo vacio, plantilla que no tapa a los vecinos) y la pieza que gira
    # es un bloque oculto (`*_rotor`) que usa los modelos originales del jar.
    for name in ("shaft", "cogwheel"):
        if name not in block_names:
            continue
        p = os.path.join(out, f"data/{NS}/horizon/block/{name}.json")
        b = json.load(open(p))
        b["template"] = "minecraft:glass"
        w(f"data/{NS}/horizon/block/{name}.json", b)
        w(f"assets/{NS}/blockstates/{name}.json", {"variants": {
            f"axis={a}": {"model": f"{NS}:block/empty"} for a in ("x", "y", "z")}})
        rot = {"x": {"x": 90, "y": 90}, "y": {}, "z": {"x": 90, "y": 180}}
        w(f"assets/{NS}/blockstates/{name}_rotor.json", {"variants": {
            f"axis={a}": {"model": f"{NS}:block/{name}", **rot[a]} for a in ("x", "y", "z")}})
        w(f"data/{NS}/horizon/block/{name}_rotor.json", {
            "template": "minecraft:stone", "properties": {"hardness": 2.0}, "item": False,
            "state_properties": {"axis": {"type": "enum", "values": ["y", "x", "z"]}},
            "default_state": {"axis": "y"}})
    w(f"assets/{NS}/models/block/empty.json", {"elements": []})

    # Motor creativo: el cuerpo se dibuja como siempre; su eje corto gira (create_kinetics) como el bloque
    # oculto `creative_motor_rotor`, con el medio eje original (`shaft_half`, que sale hacia el sur).
    if "creative_motor" in block_names:
        p = os.path.join(out, f"data/{NS}/horizon/block/creative_motor.json")
        b = json.load(open(p))
        b["template"] = "minecraft:glass"
        w(f"data/{NS}/horizon/block/creative_motor.json", b)
        turn = {"south": {}, "west": {"y": 90}, "north": {"y": 180}, "east": {"y": 270},
                "up": {"x": 90}, "down": {"x": 270}}
        w(f"assets/{NS}/blockstates/creative_motor_rotor.json", {"variants": {
            f"facing={f}": {"model": f"{NS}:block/shaft_half", **t} for f, t in turn.items()}})
        w(f"data/{NS}/horizon/block/creative_motor_rotor.json", {
            "template": "minecraft:stone", "properties": {"hardness": 2.0}, "item": False,
            "state_properties": {"facing": {"type": "enum", "values": sorted(turn)}},
            "default_state": {"facing": "south"}})

    tab_items = [f"{NS}:{b}" for b, _ in blocks if b in item_models] + [f"{NS}:{i}" for i in items]
    icon = f"{NS}:andesite_alloy" if "andesite_alloy" in items else tab_items[0]
    w(f"data/{NS}/horizon/creative_tab/create.json", {"title": "Create", "icon": icon, "items": tab_items})

    sha = hashlib.sha512(open(jar, "rb").read()).hexdigest()
    size = os.path.getsize(jar)
    manifest = f'''id = "{NS}"
name = "Create (contenido)"
version = "0.1.0"
description = "Bloques e items de Create 1.21.1 para Horizon 26.3. Solo contenido estatico: sin cinetica ni maquinas todavia."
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
                      "con_propiedades": sum(1 for _, (sp, _) in blocks if sp), "sha512": sha[:16], "size": size}))
    for n, why in skipped[:15]:
        print("omitido", n, why)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
