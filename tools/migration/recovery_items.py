"""Strict old-stack decoder and narrow component encoder for offline recovery."""
import json
import struct

from . import nbt
from .files import Refused
from .nested import BAG, BOXES

BOX = "minecraft:shulker_box"
OUTER_ITEMS = BOXES | {BAG}
MATERIALS = {"minecraft:" + name for name in (
    "diamond emerald iron_ingot gold_ingot stone redstone coal copper_ingot oak_log "
    "cobblestone lapis_lazuli amethyst_shard netherite_ingot quartz wheat"
).split()}
COMMON = {"minecraft:unbreaking": 3, "minecraft:mending": 1}
TOOLS = {**COMMON, "minecraft:efficiency": 5, "minecraft:fortune": 3, "minecraft:silk_touch": 1}
SWORDS = {**COMMON, "minecraft:sharpness": 5}
ARMOR = {**COMMON, "minecraft:protection": 4}
EQUIPMENT = {"minecraft:bow": (384, {**COMMON, "minecraft:power": 5})}
for material, uses, factor in (("iron", 250, 15), ("diamond", 1561, 33), ("netherite", 2031, 37)):
    for tool in ("axe", "pickaxe", "hoe", "shovel", "sword"):
        EQUIPMENT[f"minecraft:{material}_{tool}"] = (uses, SWORDS if tool == "sword" else TOOLS)
    for piece, base in (("helmet", 11), ("chestplate", 16), ("leggings", 15), ("boots", 13)):
        EQUIPMENT[f"minecraft:{material}_{piece}"] = (base * factor, ARMOR)


def require(condition, message):
    if not condition:
        raise Refused(message)


def schema(value, **types):
    require(isinstance(value, nbt.Compound) and value.kinds == types, "存在不支持的字段或 NBT 类型")


def same(a, b):
    if a != b or type(a) is not type(b):
        return False
    if isinstance(a, nbt.Compound):
        return a.kinds == b.kinds and all(same(a[k], b[k]) for k in a)
    if isinstance(a, nbt.TagList):
        return a.kind == b.kind and all(same(x, y) for x, y in zip(a, b))
    return True


def text(value):
    # Preserve Java modified UTF-8 by accepting only the common UTF-8 subset.
    require("\0" not in value and all(ord(ch) <= 65535 for ch in value), "名称编码超出支持范围")
    data = value.encode("utf-8")
    return struct.pack(">H", len(data)) + data


def encode(value):
    """Encode only the generated schema. Slot is the sole byte, all other numbers are ints."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, int):
        return struct.pack(">i", value)
    if isinstance(value, list):
        return struct.pack(">Bi", 10, len(value)) + b"".join(map(encode, value))
    result = bytearray()
    for key, child in value.items():
        tag = 1 if key == "Slot" else {int: 3, str: 8, list: 9, dict: 10}[type(child)]
        result.extend(bytes([tag]) + text(key))
        result.extend(struct.pack(">b", child) if tag == 1 else encode(child))
    return bytes(result) + b"\0"


def plain_name(display):
    schema(display, Name=8)
    name = display["Name"]
    require(len(name) <= 512, "名称过长")
    parsed = json.loads(name, object_pairs_hook=lambda pairs: pairs)
    require(isinstance(parsed, str) or (isinstance(parsed, list) and len(parsed) == 1
            and isinstance(parsed[0], tuple) and parsed[0][0] == "text"
            and isinstance(parsed[0][1], str)), "仅支持纯文本名称")
    return name


def equipment(name, tag):
    optional = {k: t for k, t in (("display", 10), ("RepairCost", 3)) if k in tag}
    schema(tag, Damage=3, Enchantments=9, **optional)
    durability, limits = EQUIPMENT[name]
    require(0 <= tag["Damage"] < durability, "装备损伤越界")
    result = {"minecraft:damage": tag["Damage"]}
    if "display" in tag:
        result["minecraft:custom_name"] = plain_name(tag["display"])
    if "RepairCost" in tag:
        require(tag["RepairCost"] > 0, "铁砧修复费用异常")
        result["minecraft:repair_cost"] = tag["RepairCost"]
    levels = {}
    for enchant in tag["Enchantments"]:
        schema(enchant, id=8, lvl=2)
        key = enchant["id"]
        require(key not in levels and 1 <= enchant["lvl"] <= limits.get(key, 0),
                "附魔重复、不适用或等级越界")
        levels[key] = enchant["lvl"]
    require(levels, "缺少附魔")
    require(not {"minecraft:fortune", "minecraft:silk_touch"} <= levels.keys(),
            "时运与精准采集不能同时恢复")
    result["minecraft:enchantments"] = {"levels": levels}
    return result


def contents(items, bag):
    require(items.kind == 10, "物品列表类型异常")
    require(len(items) == 27 if bag else 1 <= len(items) <= 27, "容器槽位数量异常")
    slots = {}
    for entry in items:
        schema(entry, Slot=3 if bag else 1, id=8, Count=1, **({"tag": 10} if "tag" in entry else {}))
        slot, name, count = entry["Slot"], entry["id"], entry["Count"]
        require(0 <= slot < 27 and slot not in slots, "内槽越界或重复")
        stack = {"id": name, "count": count}
        if name in EQUIPMENT and count == 1 and "tag" in entry:
            stack["components"] = equipment(name, entry["tag"])
        elif bag and name == "minecraft:air" and not count and "tag" not in entry:
            stack = {}
        else:
            require(name in MATERIALS and 1 <= count <= 64 and "tag" not in entry,
                    "内含物或数量不支持")
        slots[slot] = stack
    require(any(slots.values()), "旧容器为空")
    return [{"slot": index, "item": slots[index]} for index in sorted(slots)]


def restore(old, new):
    schema(old, Slot=1, id=8, Count=1, tag=10)
    legacy = "components" in new
    schema(new, Slot=1, id=8, count=3, **({"components": 10} if legacy else {}))
    name, tag = old["id"], old["tag"]
    require(name in OUTER_ITEMS and name == new["id"] and old["Count"] == new["count"] == 1
            and old["Slot"] == new["Slot"], "外层物品、槽位或数量不匹配")
    if legacy:
        require(name == BAG and set(new["components"]) == {"minecraft:custom_data"}
                and same(new["components"]["minecraft:custom_data"], tag),
                "目标组件已有数据或与旧档冲突")
    if name == BAG:
        schema(tag, Tier=3, StorageSlots=3, UpgradeSlots=3, ToolSlots=3,
               SleepingBagColor=3, RenderInfo=10, Inventory=10)
        inv = tag["Inventory"]
        schema(inv, Size=3, Items=9)
        require([tag[k] for k in ("Tier", "StorageSlots", "UpgradeSlots", "ToolSlots",
                                  "SleepingBagColor")] == [0, 27, 2, 2, -1]
                and not tag["RenderInfo"] and inv["Size"] == 27, "仅支持基础背包布局")
        rows = contents(inv["Items"], True)
        components = {"travelersbackpack:backpack_container": rows,
                      "travelersbackpack:render_info": {"RenderInfo": {}},
                      "travelersbackpack:storage_slots": 27, "travelersbackpack:upgrade_slots": 2,
                      "travelersbackpack:tool_slots": 2, "travelersbackpack:sleeping_bag_color": -1}
    else:
        schema(tag, BlockEntityTag=10)
        block = tag["BlockEntityTag"]
        schema(block, id=8, Items=9)
        require(block["id"] == BOX, "潜影盒类型冲突")
        rows = contents(block["Items"], False)
        components = {"minecraft:container": rows}
    result = {"Slot": new["Slot"], "id": name, "count": 1, "components": components}
    return encode(result), {"id": name, "target": "legacy" if legacy else "bare",
                            "contents": [row for row in rows if row["item"]]}
