"""Read only recognized main inventories. Missing or conflicting data never means empty."""
from .attributes import attributes, compound
from .world import slots

BAG = "travelersbackpack:standard"
MAIN = "travelersbackpack:backpack_container"
BOXES = {"minecraft:shulker_box"} | {
    f"minecraft:{color}_shulker_box" for color in
    "white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black".split()}
MAX_DEPTH = 3
MESSAGES = {
    "legacy_only": "仅见旧版主仓字段，未证明新版能读取。请保留旧档。",
    "dual": "新旧主仓字段并存，暂停操作。不要合并两份记录或继续写入。",
    "depth_limit": "已达三层读取上限，请在旧版副本打开更深层库存。",
    "unknown": "内部结构未核实，不能按空仓处理。",
    "unsupported": "未支持此类内部存储，请在旧版副本中核对。",
}


def unpack(raw, modern, bag):
    if not isinstance(raw, list) or len(raw) > 27 or (bag and len(raw) != 27):
        raise ValueError()
    seen, stacks = set(), []
    for row in raw:
        slot = compound(row).get("slot" if modern else "Slot")
        if type(slot) is not int or not 0 <= slot < 27 or slot in seen:
            raise ValueError()
        seen.add(slot)
        if modern:
            if set(row) != {"slot", "item"}:
                raise ValueError()
            item = compound(row["item"])
            if bag and not item:
                continue
            if "Slot" in item or "slot" in item:
                raise ValueError()
            stacks.append(dict(item, Slot=slot))
        elif bag and row.get("id") == "minecraft:air":
            if set(row) != {"Slot", "id", "Count"} or type(row["Count"]) is not int or row["Count"] != 0:
                raise ValueError()
        else:
            stacks.append(row)
    return stacks


def bag_rows(props, modern):
    if modern:
        size = props.get("travelersbackpack:storage_slots")
        if type(size) is not int or size != 27:
            raise ValueError()
        return props[MAIN]
    inventory = compound(props["Inventory"])
    if (any(type(x) is not int for x in (props.get("StorageSlots"), inventory.get("Size"), props.get("Tier")))
            or props["StorageSlots"] != 27 or inventory["Size"] != 27 or props["Tier"] != 0 or MAIN in props):
        raise ValueError()
    return inventory["Items"]


def side(props, modern):
    """Read identifiers and counts only. Never mix these records with usable inventory."""
    try:
        stacks = unpack(bag_rows(props, modern), modern, True)
        return {s["slot"]: s for s in slots(stacks, range(27), 3955 if modern else 3465)}
    except (KeyError, ValueError, TypeError, RecursionError):
        return None


def read(obj, version, placeholders, depth=0):
    name = obj["id"]
    bag = name == BAG
    if not bag and name not in BOXES:
        return None
    if depth >= MAX_DEPTH:
        return {"state": "depth_limit"}
    modern = version == 3955
    try:
        if (version not in (3465, 3955) or obj.get("count" if modern else "Count") != 1
                or ("tag" if modern else "components") in obj):
            raise ValueError()
        props = compound(obj["components" if modern else "tag"])
        if modern:
            custom = compound(props.get("minecraft:custom_data", {}))
            if bag and "Inventory" in custom:
                return {"state": "dual" if MAIN in props else "legacy_only",
                        "legacy": side(custom, False), "current": side(props, True) if MAIN in props else None}
            if bag:
                raw = bag_rows(props, True)
            else:
                block = compound(props.get("minecraft:block_entity_data", {}))
                if ("LootTable" in block or "Items" in block or "BlockEntityTag" in custom
                        or "minecraft:container_loot" in props):
                    raise ValueError()
                raw = props["minecraft:container"]
        elif bag:
            raw = bag_rows(props, False)
        else:
            block = compound(props["BlockEntityTag"])
            if "LootTable" in block or block.get("id", "minecraft:shulker_box") != "minecraft:shulker_box":
                raise ValueError()
            raw = block["Items"]
        stacks = unpack(raw, modern, bag)
        parsed = slots(stacks, range(27), version)
        by_slot = {s["Slot"]: s for s in stacks}
        for item in parsed:
            source = by_slot[item["slot"]]
            item.update(attributes(source, version, placeholders))
            attach(item, source, version, placeholders, depth+1)
        return {"state": "read", "items": parsed}
    except (KeyError, ValueError, TypeError, RecursionError):
        return {"state": "unknown"}


def attach(record, obj, version, placeholders, depth=0):
    inner = read(obj, version, placeholders, depth)
    if inner is not None:
        record["inner"] = inner
        if "nested_storage" not in record["flags"]:
            record["flags"].append("nested_storage")
    elif set(record["flags"]) & {"nested_storage", "storage_network"}:
        record["inner"] = {"state": "unsupported"}


def walk(item, path=()):
    """One visit per observed physical slot. The path excludes the outer slot."""
    yield path, item
    for child in item.get("inner", {}).get("items", ()):
        yield from walk(child, (*path, child["slot"]))
