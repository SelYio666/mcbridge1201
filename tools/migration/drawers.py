"""Only restore missing equipment attributes, never replace a drawer's quantity."""
from . import nbt
from .recovery_items import EQUIPMENT, encode, equipment, require, schema

ENTITY = "extended_drawers:drawer"
BLOCK = "extended_drawers:quad_drawer"


def stack(obj, amount, index, version):
    """Shared with the read-only audit so preview fingerprints use the same representation."""
    row = {key: value for key, value in obj.items() if key != "item"}
    row.update(id=obj["item"], Slot=index)
    row["Count" if version == 3465 else "count"] = amount
    return row


def locate(block, state, slot):
    schema(block, x=3, y=3, z=3, id=8, keepPacked=1, items=9)
    cells = block["items"]
    require(state == BLOCK and not block["keepPacked"] and cells.kind == 10
            and len(cells) == 4 and 0 <= slot < 4, "仅支持完整的 Extended Drawers 四格抽屉")
    layout = []
    for cell in cells:
        schema(cell, item=10, amount=4, voiding=1, duping=1, hidden=1, locked=1,
               capacityUpgrade=10, limiter=10)
        require(not any(cell[k] for k in ("locked", "voiding", "duping", "hidden")),
                "抽屉包含锁定、虚空、复制或隐藏状态")
        for field in ("capacityUpgrade", "limiter"):
            schema(cell[field], item=8)
            require(cell[field]["item"] == "minecraft:air", "抽屉带有升级件或限量器")
        obj = cell["item"]
        require(obj.kinds.get("item") == 8 and cell["amount"] >= 0
                and (obj["item"] == "minecraft:air") == (cell["amount"] == 0),
                "抽屉的物品标识或数量异常")
        layout.append((obj["item"], cell["amount"]))
    return cells[slot]["item"], layout


def fingerprint(obj, layout, slot, version):
    return nbt.digest(stack(obj, layout[slot][1], slot, version))


def restore(old, new, amount):
    schema(old, item=8, tag=10)
    require(new.kinds == {"item": 8}, "目标抽屉已有组件或其他数据，拒绝覆盖")
    name = old["item"]
    require(name in EQUIPMENT and name == new["item"] and amount == 1,
            "仅支持同格、同标识、数量为 1 的附魔装备")
    components = equipment(name, old["tag"])
    return encode({"item": name, "components": components}), {
        "id": name, "target": "drawer", "amount": amount, "components": components}
