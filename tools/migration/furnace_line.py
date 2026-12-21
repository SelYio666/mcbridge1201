"""A single vertical Tech Reborn sand-to-glass fixture. No simulated ticks or writes."""
from . import electric
from .world import slots

HOPPER = "minecraft:hopper"
BARREL = "minecraft:barrel"
SAND = "minecraft:sand"
GLASS = "minecraft:glass"
FIELDS = ("upper", "input", "output", "lower", "barrel")


def configured(block, version):
    redstone = block["redstoneConfig"]
    if version == 3465:
        if redstone != {"item_io": 0, "power_io": 0} or redstone.kinds != {"item_io": 3, "power_io": 3}:
            return False
    elif redstone != {"elements": {}}:
        return False
    for i in range(3):
        entry = block["slotConfig"][f"slot_{i}"]
        if entry.kinds != {"slotID": 3, "input": 1, "output": 1, "filter": 1,
                            **{f"side_{j}": 10 for j in range(6)}}:
            return False
        if any(entry[k] for k in ("input", "output", "filter")):
            return False
        for j in range(6):
            side = entry[f"side_{j}"]
            mode = {(0, 1): 1, (1, 0): 2}.get((i, j), 0)
            if (side.kinds != {"side": 3, "slot": 3, "config": 10}
                    or side["config"].kinds != {"config": 3}
                    or side != {"side": j, "slot": i, "config": {"config": mode}}):
                return False
    return True


def container(block, state, name, version, placeholders):
    """Keep observed units separate from evidence of a usable transfer path."""
    if not block or block["id"] != name or name in placeholders or state.get("Name") != name:
        return None, False
    schema = dict(id=8, x=3, y=3, z=3, keepPacked=1, Items=9)
    if name == HOPPER:
        schema["TransferCooldown"] = 3
    if block.kinds != schema or block["keepPacked"] or block["Items"].kind not in (0, 10):
        return None, False
    count, tag = ("Count", 1) if version == 3465 else ("count", 3)
    if any(i.kinds != {"id": 8, "Slot": 1, count: tag} or not 1 <= i[count] <= 64 for i in block["Items"]):
        return None, False
    try:
        items = slots(block["Items"], range(5 if name == HOPPER else 27), version)
    except ValueError:
        return None, False
    props = state.get("Properties")
    if name == HOPPER:
        ok = props == {"facing": "down", "enabled": "true"} and block["TransferCooldown"] == 0
    else:
        ok = props == {"facing": "north", "open": "false"}
    return items, ok


def observe(pos, blocks, palette, version, items, placeholders):
    x, y, z = pos
    above, below, end = [(x, y + dy, z) for dy in (1, -1, -2)]
    if not any((blocks.get(p) or {}).get("id") == HOPPER for p in (above, below)):
        return None
    upper, feed = container(blocks.get(above), palette(above), HOPPER, version, placeholders)
    lower, drop = container(blocks.get(below), palette(below), HOPPER, version, placeholders)
    barrel, store = container(blocks.get(end), palette(end), BARREL, version, placeholders)
    props = palette(pos).get("Properties")
    machine = props in ({"active": "true", "facing": "north"}, {"active": "false", "facing": "north"})
    matched = (items is not None and feed and drop and store and machine
               and configured(blocks[pos], version) and not {SAND, GLASS}.intersection(placeholders)
               and all(i["id"] == SAND for i in upper)
               and all(i["id"] == GLASS for i in lower + barrel)
               and all((i["slot"], i["id"]) in ((0, SAND), (1, GLASS)) for i in items))
    def units(rows, slot=None):
        if rows is None:
            return None
        return sum(i["count"] for i in rows if slot is None or i["slot"] == slot)
    return dict(matched=matched, upper=units(upper), input=units(items, 0), output=units(items, 1),
                lower=units(lower), barrel=units(barrel))


def summary(lines):
    return {"observed": len(lines), "unverified": sum(not r["matched"] for r in lines.values()),
            "upperLoaded": sum(bool(r["upper"]) for r in lines.values()),
            "lowerLoaded": sum(bool(r["lower"]) for r in lines.values())}


def compare(before, after, paired):
    delta = None
    if paired and before and after and before["matched"] and after["matched"]:
        delta = sum(after[k] - before[k] for k in FIELDS)
    return {"before": before, "after": after, "delta": delta}


def describe(row):
    if not row:
        return "未识别"
    values = " / ".join(str(row[k]) if row[k] is not None else "?" for k in FIELDS)
    return values + ("（布局匹配）" if row["matched"] else "（连接或物料未核实）")
