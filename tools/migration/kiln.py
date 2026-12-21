"""Narrow Emi's Kiln observations for the tested sand-to-glass case."""
from .world import slots

ID = "emis_kiln:kiln"
MATERIALS = ("minecraft:sand", "minecraft:coal", "minecraft:glass")
# SHA-512 of the two 1.21.1 artifacts used for the first load, independent of filename.
BUILDS = {
    ("60648fccca8c64b8c800a4961a70959e96dae347e76323d1f075f3db1c1bc57f"
     "00e2728041ecdf55384409a241ccc58abd8eed8e8546ec05594baddb691844f9"): "1.0.0",
    ("b637bb9ec9b8f8091cde48a0753d9ace32dc335f57e972c8c90b520f7d82b755"
     "7d094160cd78b090a6bd2f0b6b0be31824b76444f764596d28e9173302669406"): "1.1.0",
}
NOTES = {
    "1.0.0": "目标文件匹配实验用 1.0.0。首次开档仅得到 2 块玻璃，存盘后换 1.1.0 仍为 2 块。请先核对目标版本，从未升级的备份另取副本。",
    "1.1.0": "目标文件匹配实验用 1.1.0。首次开档得到 4 块玻璃。不能据此判断其他配方或已升级存档。",
    "unknown": "无法唯一匹配实验文件。请核对目标模组及实际加载版本。",
}
ADVICE = "在旧版副本停止上料，取回原料和成品。升级后存盘重启，再核对库存。"


def summary(records, hashes, unreadable):
    values = records.values()
    build = BUILDS.get(hashes[0], "unknown") if len(hashes) == 1 and not unreadable else "unknown"
    return {"observed": len(records), "unverified": sum(v is None for v in values),
            "loaded": sum(v is not None and v["sand"] > 0 for v in values),
            "targetBuild": build, "advice": NOTES[build] + ADVICE if records else ""}


def read(block, version, state, audit):
    def require(ok):
        if not ok:
            raise ValueError("unsupported_kiln")

    require(version in (3465, 3955) and block.kinds == dict(
        id=8, x=3, y=3, z=3, keepPacked=1, Items=9, BurnTime=2, CookTime=2, CookTimeTotal=2, RecipesUsed=10))
    require(not block["keepPacked"] and block["BurnTime"] >= 0
            and 0 <= block["CookTime"] < block["CookTimeTotal"] == 200)
    require(state == {"Name": ID, "Properties": {"facing": "north", "lit": "true" if block["BurnTime"] else "false"}})
    recipes = block["RecipesUsed"]
    require(not recipes or (recipes.kinds == {"minecraft:glass": 3} and recipes["minecraft:glass"] >= 0))
    raw = block["Items"]
    require(raw.kind in (0, 10))
    count, kind = ("Count", 1) if version == 3465 else ("count", 3)
    amounts = [0, 0, 0]
    for stack in raw:
        require(stack.kinds == {"Slot": 1, "id": 8, count: kind} and 1 <= stack[count] <= 64)
        slot = stack["Slot"]
        require(slot in range(3) and stack["id"] == MATERIALS[slot] and stack["id"] not in audit.placeholders)
        amounts[slot] = stack[count]
    return slots(raw, range(3), version, audit), dict(
        sand=amounts[0], coal=amounts[1], glass=amounts[2], burn=block["BurnTime"], progress=block["CookTime"])


def describe(v):
    if v is None:
        return "未核实"
    return (f'沙 {v["sand"]}，煤 {v["coal"]}，玻璃 {v["glass"]}，'
            f'燃烧剩余 {v["burn"]} 刻，加工进度 {v["progress"]}/200')


def compare(key, ref, old, new, known, local):
    left, right = old.kilns.get(key), new.kilns.get(key)
    delta, status = None, "unverified"
    if known and left is not None and right is not None:
        delta = right["sand"] + right["glass"] - left["sand"] - left["glass"]
        status = "fewer" if delta < 0 else "more" if delta > 0 else "same"
    row = dict(ref=ref, before=left, after=right, delta=delta, status=status)
    if local:
        row.update(dimension=key[1], position=list(key[2]))
    return row
