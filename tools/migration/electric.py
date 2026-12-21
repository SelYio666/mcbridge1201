"""Observed Tech Reborn electric furnace inventory and stored energy only."""
from .world import slots

ID = "techreborn:electric_furnace"


def layout(ok):
    if not ok:
        raise ValueError("unsupported_electric_furnace")


def read(block, version, state, audit):
    layout(state == ID and version in (3465, 3955))
    layout(block.kinds == dict(id=8, x=3, y=3, z=3, keepPacked=1, Items=10, Upgrades=10,
                               PowerAcceptor=10, slotConfig=10, redstoneConfig=10))
    config = block["slotConfig"]
    layout(config.kinds == dict(size=3, slot_0=10, slot_1=10, slot_2=10) and config["size"] == 3)
    for index in range(3):
        entry = config[f"slot_{index}"]
        layout(entry.kinds.get("slotID") == 3 and entry["slotID"] == index)
    upgrades = block["Upgrades"]
    layout(not block["keepPacked"] and upgrades.kinds == {"Items": 9}
           and not upgrades["Items"] and upgrades["Items"].kind in (0, 10))
    power = block["PowerAcceptor"]
    layout(power.kinds == {"energy": 4} and 0 <= power["energy"] <= 1000)
    store = block["Items"]
    layout(store.kinds == {"Items": 9} and store["Items"].kind in (0, 10))
    count, kind = ("Count", 1) if version == 3465 else ("count", 3)
    for item in store["Items"]:
        layout(item.kinds == {"Slot": 1, "id": 8, count: kind} and 1 <= item[count] <= 64)
    return slots(store["Items"], range(3), version, audit), power["energy"]


def compare(key, ref, old, new, known, local):
    before, after = old.power.get(key), new.power.get(key)
    paired = known and before is not None and after is not None
    if paired:
        delta = after - before
        status = "changed" if delta else "same"
    else:
        delta, status = None, "unverified"
    row = {"ref": ref, "before": before, "after": after, "delta": delta, "status": status}
    if local:
        row.update(dimension=key[1], position=list(key[2]))
    return row
