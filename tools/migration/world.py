"""Inventory local, closed Java worlds. Never infer private mod storage from a slot count."""
from collections import Counter, defaultdict
from contextlib import nullcontext
import hashlib
import os
import re
import uuid

from .files import Refused, directory, reader
from .nbt import digest, read_dat
from .regions import children, dimensions, scan_dimension

CONTAINERS = {
    "minecraft:chest": 27, "minecraft:trapped_chest": 27, "minecraft:barrel": 27,
    "minecraft:shulker_box": 27, "minecraft:hopper": 5, "minecraft:dispenser": 9,
    "minecraft:dropper": 9, "minecraft:furnace": 3, "minecraft:blast_furnace": 3,
    "minecraft:smoker": 3, "minecraft:brewing_stand": 5, "minecraft:crafter": 9,
}
PLAYER_SLOTS = {*range(36), *range(100, 104), -106}
IDENTIFIER = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")


def slots(raw, allowed, version, audit=None):
    if not isinstance(raw, list):
        raise ValueError("missing_or_invalid_item_list")
    seen = set()
    result = []
    for obj in raw:
        if not isinstance(obj, dict):
            raise ValueError("invalid_stack")
        item, slot = obj.get("id"), obj.get("Slot")
        if type(slot) is not int or slot not in allowed or slot in seen:
            raise ValueError("invalid_or_duplicate_slot")
        if not isinstance(item, str) or not IDENTIFIER.fullmatch(item) or item == "minecraft:air":
            raise ValueError("invalid_item_id")
        # Never infer 1 from a missing count. Preserve a clear distinction between
        # a legacy stack and an incomplete components-era record.
        key = "count" if version == 3955 else "Count"
        count = obj.get(key)
        if type(count) is not int or count <= 0 or ("count" in obj and "Count" in obj):
            raise ValueError("missing_or_ambiguous_count")
        seen.add(slot)
        record = {"slot": slot, "id": item, "count": count, "recordSha256": digest(obj)}
        if audit is not None:
            record.update(audit.fields(obj, version))
        result.append(record)
    return sorted(result, key=lambda item: item["slot"])


def player_data(world, data, audit=None):
    groups = defaultdict(list)
    problems = []

    def collect(record, source, filename=None):
        if not isinstance(record, dict):
            raise ValueError("invalid_player")
        actor = record.get("UUID")
        if not isinstance(actor, tuple) or actor[0] != 11 or len(actor[1]) != 16:
            raise ValueError("missing_uuid")
        if filename is not None and str(uuid.UUID(bytes=actor[1])) != filename.lower():
            raise ValueError("player_identity_mismatch")
        identity = hashlib.sha256(actor[1]).hexdigest()
        version = record.get("DataVersion", data["DataVersion"])
        if audit is not None and version != data["DataVersion"]:
            audit.older_players.add(identity)
        row = {"from": source}
        for field, allowed in (("Inventory", PLAYER_SLOTS), ("EnderItems", range(27))):
            try:
                if type(version) is not int or version not in (3465, 3955):
                    raise ValueError("unknown_player_version")
                row[field] = slots(record.get(field), allowed, version, audit)
            except ValueError as exc:
                row[field] = None
                problems.append({"from": source, "field": field, "reason": str(exc)})
        groups[identity].append(row)

    if "Player" in data:
        try:
            collect(data["Player"], "level.dat")
        except ValueError as exc:
            problems.append({"from": "level.dat", "reason": str(exc)})
    for position, path in enumerate(children(world / "playerdata")):
        if path.suffix.lower() != ".dat":
            continue
        label = f"playerdata#{position + 1}"
        try:
            collect(read_dat(path), label, path.stem)
        except Refused:
            raise
        except (ValueError, OSError) as exc:
            problems.append({"from": label, "reason": "read_failed" if isinstance(exc, OSError) else str(exc)})

    actors = []
    for identity, variants in sorted(groups.items()):
        result = {"actorSha256": identity, "sources": [v["from"] for v in variants]}
        for field in ("Inventory", "EnderItems"):
            choices = [row[field] for row in variants]
            if None in choices or any(value != choices[0] for value in choices):
                result[field] = None
                result[field + "Variants"] = choices
                if None not in choices:
                    problems.append({"field": field, "actorSha256": identity, "reason": "conflict"})
            else:
                result[field] = choices[0]
        actors.append(result)
    return actors, problems


class Ledger:
    def __init__(self, audit=None):
        self.audit = audit
        self.containers = []
        self.unsupported = Counter()
        self.problems = []
        self.ender_blocks = 0

    def chunk(self, dim, chunk):
        if self.audit is not None:
            self.audit.chunk(dim, chunk)
        spot = {"dimension": dim, "chunk": [chunk["xPos"], chunk["zPos"]]}
        blocks = chunk.get("block_entities")
        if not isinstance(blocks, list):
            self.problems.append({**spot, "reason": "missing_block_entities"})
            return
        valid = {}
        for block in blocks:
            if not isinstance(block, dict) or not isinstance(block.get("id"), str):
                self.problems.append({**spot, "reason": "invalid_block_entity"})
                continue
            pos = tuple(block.get(k) for k in "xyz")
            if (not all(type(v) is int for v in pos)
                    or pos[0] // 16 != chunk["xPos"] or pos[2] // 16 != chunk["zPos"]):
                self.problems.append({**spot, "reason": "block_outside_chunk"})
                continue
            if pos in valid:
                self.problems.append({**spot, "reason": "duplicate_block_position"})
                valid[pos] = None
            else:
                valid[pos] = block
        for pos, block in valid.items():
            if block is None:
                continue
            key = block["id"]
            if self.audit is not None and key not in CONTAINERS:
                self.audit.other(dim, pos, block, chunk["DataVersion"])
            if key == "minecraft:ender_chest":
                self.ender_blocks += 1
            elif key not in CONTAINERS:
                self.unsupported[key] += 1
            else:
                info = {"dimension": dim, "pos": list(pos), "id": key}
                try:
                    if "LootTable" in block:
                        if self.audit is not None:
                            self.audit.loot_table(dim, pos, block)
                        raise ValueError("unresolved_loot_table")
                    items = slots(block.get("Items"), range(CONTAINERS[key]), chunk["DataVersion"], self.audit)
                except ValueError as exc:
                    self.problems.append({**info, "reason": str(exc)})
                    items = None
                self.containers.append({**info, "items": items})


def observed(groups):
    counts = Counter()
    lists = 0
    for group in groups:
        if group is not None:
            lists += 1
            for item in group:
                counts[item["id"]] += item["count"]
    return {"listsRead": lists, "items": dict(sorted(counts.items())) if lists else None}


def scan_world(value, *, audit=None):
    world = directory(value)
    lock = world / "session.lock"
    with reader(lock) if os.path.lexists(lock) else nullcontext():
        data = read_dat(world / "level.dat").get("Data")
        if not isinstance(data, dict) or type(data.get("DataVersion")) is not int:
            raise Refused("世界元数据缺少有效的 DataVersion")
        version = data["DataVersion"]
        if version not in (3465, 3955):
            raise Refused("仅支持 Java 1.20.1 和 1.21.1 的世界副本")
        settings = data.get("WorldGenSettings", {})
        declared = settings.get("dimensions", {}) if isinstance(settings, dict) else None
        if not isinstance(declared, dict):
            raise Refused("无法识别维度声明")
        if audit is not None:
            audit.level(version, settings)
        actors, issues = player_data(world, data, audit)
        ledger = Ledger(audit)
        dims = []
        for name, folder in dimensions(world, declared).items():
            dims.append(scan_dimension(name, folder, lambda chunk: ledger.chunk(name, chunk)))
    totals = {"containers": observed(row["items"] for row in ledger.containers),
              "inventory": observed(p["Inventory"] for p in actors),
              "ender": observed(p["EnderItems"] for p in actors)}
    gaps = bool(issues or ledger.problems or any(d["status"] != "read" for d in dims))
    return {"schema": "mcbridge.world/1", "dataVersion": version,
            "status": "partial" if gaps else "scanned", "dimensions": dims,
            "players": actors, "playerProblems": issues, "containerProblems": ledger.problems,
            "enderChestBlocks": ledger.ender_blocks, "containers": ledger.containers,
            "otherBlockEntities": dict(sorted(ledger.unsupported.items())),
            "observedDirectSlots": totals,
            "limits": ["direct_slots_only", "no_entities_or_private_storage", "no_gameplay_verdict"]}
