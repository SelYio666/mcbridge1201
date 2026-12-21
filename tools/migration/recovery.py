"""Plan narrow stack replacements in memory, then publish a verified world copy."""
from collections import defaultdict
import hashlib
import struct
import zlib

from . import drawers, files, nbt, regions, snapshot, transfers
from .audit import block_state
from .recovery_items import require, restore, schema
from .world import CONTAINERS

CHESTS = {name: CONTAINERS[name] for name in (
    "minecraft:chest", "minecraft:trapped_chest", "minecraft:barrel",
    "minecraft:dispenser", "minecraft:dropper")}
CHESTS["more_chests:iron_chest"] = 54


class Tracked(nbt.Decoder):
    """Track compound byte ranges so unrelated NBT never needs re-encoding."""
    def __init__(self, data):
        super().__init__(data)
        self.spans = {}

    def node(self, tag, depth):
        start = self.pos
        value = super().node(tag, depth)
        if tag == 10 and ("Slot" in value or "item" in value):
            self.spans[id(value)] = start, self.pos
        return value


def locate(chunk, selection):
    x, y, z, slot = selection
    matches = [b for b in chunk["block_entities"] if (b["x"], b["y"], b["z"]) == (x, y, z)]
    require(len(matches) == 1, "找不到唯一容器")
    block = matches[0]
    if block["id"] == drawers.ENTITY:
        obj, layout = drawers.locate(block, block_state(chunk, (x, y, z)), slot)
        return drawers.ENTITY, obj, layout
    schema(block, x=3, y=3, z=3, id=8, Items=9, keepPacked=1)
    name = block["id"]
    require(name in CHESTS and not block["keepPacked"] and block_state(chunk, (x, y, z)) == name,
            "方块与箱子类型不符")
    by_slot = {}
    for item in block["Items"]:
        require(isinstance(item, nbt.Compound) and item.kinds.get("Slot") == 1
                and 0 <= item["Slot"] < CHESTS[name] and item["Slot"] not in by_slot,
                "箱子槽位异常")
        by_slot[item["Slot"]] = item
    require(slot in by_slot, "目标槽位没有外层物品")
    return name, by_slot[slot], None


def chunk_at(data, location, version, cx, cz):
    start, capacity = (n * 4096 for n in location)
    size, codec = struct.unpack_from(">IB", data, start)
    require(codec == 2 and 1 < size <= capacity - 4, "仅支持完整的内置 zlib 区块")
    decoder = Tracked(nbt.inflate(data[start + 5:start + 4 + size], codec))
    chunk = decoder.root()
    require(all(chunk.kinds.get(k) == 3 for k in ("xPos", "zPos", "DataVersion"))
            and (chunk["xPos"], chunk["zPos"], chunk["DataVersion"]) == (cx, cz, version)
            and chunk["Status"] == "minecraft:full", "区块坐标、版本或状态不符")
    return decoder, chunk


def patch(old, new, selections, observed):
    before, after = old[1], new[1]
    edits, rows = [], []
    for sel in selections:
        left, source, prior = locate(before, sel)
        right, target, current = locate(after, sel)
        require(left == right, "容器类型改变")
        require(prior == current, "四格抽屉物品标识或数量改变，拒绝恢复")
        if observed is not None:
            signatures = ([drawers.fingerprint(source, prior, sel[3], 3465),
                           drawers.fingerprint(target, current, sel[3], 3955)]
                          if prior is not None else [nbt.digest(source), nbt.digest(target)])
            require(observed.get(sel) == signatures,
                    "所选槽位在体检后发生变化，请重新体检")
        if prior is not None:
            replacement, detail = drawers.restore(source, target, prior[sel[3]][1])
        else:
            replacement, detail = restore(source, target)
        edits.append((*new[0].spans[id(target)], replacement))
        rows.append({"slot": list(sel), "chest": left, **detail})
    raw = new[0].raw
    for first, last, value in sorted(edits, reverse=True):
        raw = raw[:first] + value + raw[last:]
    require(len(raw) <= nbt.MAX_BYTES, "新区块过大")
    packed = zlib.compress(raw, 9)
    return struct.pack(">IB", len(packed) + 1, 2) + packed, rows, raw, edits


def metadata(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def read_region(root, key, expected):
    with files.reader(root / key) as stream:
        data = stream.read(expected["size"] + 1)
    require(metadata(data) == expected and len(data) >= 8192 and not len(data) % 4096,
            "区域文件发生变化或不完整")
    rows, bad = regions.locations(data[:4096], len(data))
    require(not bad, "区域索引损坏或扇区重叠")
    return bytearray(data), rows


def seed(world, version):
    data = nbt.read_dat(world / "level.dat")["Data"]
    settings = data["WorldGenSettings"]
    require(data.kinds["DataVersion"] == 3 and data["DataVersion"] == version
            and settings.kinds["seed"] == 4, "世界版本或种子格式不符")
    return settings["seed"]


def select(slots):
    require(1 <= len(slots) <= 64 and len(set(slots)) == len(slots), "请选择 1 至 64 个不同槽位")
    groups = defaultdict(lambda: defaultdict(list))
    for x, y, z, slot in sorted(slots):
        require(-30000000 <= x < 30000000 and -30000000 <= z < 30000000
                and -64 <= y <= 319 and 0 <= slot < 54, "坐标或槽位越界")
        key = f"region/r.{x // 512}.{z // 512}.mca"
        groups[key][x // 16, z // 16].append((x, y, z, slot))
    return groups


def prepare(roots, inventories, groups, observed):
    require(seed(roots[0], 3465) == seed(roots[1], 3955), "世界种子不一致")
    total = sum(tree["files"][key]["size"] for tree, _ in inventories for key in groups)
    require(total <= 128 << 20, "选中区域文件合计超过 128 MiB，请缩小范围")
    changes, details = {}, []
    for key, chunks in groups.items():
        (old, a), (new, b) = [read_region(root, key, inv[0]["files"][key])
                               for root, inv in zip(roots, inventories)]
        for (cx, cz), selections in chunks.items():
            index = cx % 32 + 32 * (cz % 32)
            require(index in a and index in b, "缺少对应区块")
            packed, rows, raw, edits = patch(
                chunk_at(old, a[index], 3465, cx, cz),
                chunk_at(new, b[index], 3955, cx, cz), selections, observed)
            start, capacity = (n * 4096 for n in b[index])
            require(len(packed) <= capacity, "原有扇区空间不足")
            new[start:start + capacity] = packed.ljust(capacity, b"\0")
            decoder, checked = chunk_at(new, b[index], 3955, cx, cz)
            require(decoder.raw == raw, "区块回读失败")
            for sel, (_, _, expected) in zip(selections, edits):
                _, item, _ = locate(checked, sel)
                first, last = decoder.spans[id(item)]
                require(raw[first:last] == expected, "写入槽位复核失败")
            details.extend(rows)
        changes[key] = new
    return changes, details


def recover(source, upgraded, slots, output=None, confirm=None, *, observed=None):
    require((output is None) == (confirm is None), "生成副本需同时指定 --output 和 --confirm")
    groups = select(slots)
    roots = files.directory(source), files.directory(upgraded)
    files.disjoint(*roots)
    inventories = [files.inventory(root) for root in roots]
    changes, details = prepare(roots, inventories, groups, observed)
    tree = inventories[1][0]
    expected = dict(tree, files={**tree["files"], **{k: metadata(v) for k, v in changes.items()}})
    plan = {"format": "mcbridge.recovery/1", "old": files.fingerprint(inventories[0][0]),
            "upgraded": files.fingerprint(tree), "result": files.fingerprint(expected),
            "regions": sorted(changes), "changes": details,
            "transferCheck": transfers.check(roots, details)}
    pin = files.fingerprint(plan)
    report = {"plan": plan, "pin": pin}
    if output is not None:
        require(pin == confirm, "计划已变更或确认码错误，请重新预览")
        work = files.destination(output, roots)
        files.require_new(work)
        require(not snapshot.space(work.parent, tree, 1)["missingBytes"], "磁盘空间不足")
        work.mkdir(mode=0o700)
        stage = work / ".building"
        stage.mkdir(mode=0o700)
        snapshot.copy_tree(roots[1], work, stage, tree, changes)
        for key, data in changes.items():
            with files.new_file(work, stage / key) as stream:
                stream.write(data)
        require(files.inventory(stage)[0] == expected, "副本校验失败")
    require([files.inventory(root) for root in roots] == inventories, "输入存档在处理期间发生变化")
    if output is not None:
        files.save(work, work / "plan.json", report)
        files.require_new(work / "ready")
        stage.rename(work / "ready")
        files.sync_dir(work)
    return dict(report, status="preview" if output is None else "ready")
