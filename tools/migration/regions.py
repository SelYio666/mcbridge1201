"""Scan all occupied locations in terrain region files, including negative coordinates."""
from collections import Counter
import os
import re
import struct

from .files import Refused, directory, inspect, reader, signature
from .nbt import Decoder, Unknown, inflate

SECTOR = 4096
REGION = re.compile(r"r\.(-?(?:0|[1-9][0-9]{0,8}))\.(-?(?:0|[1-9][0-9]{0,8}))\.mca")
VANILLA = {"minecraft:overworld": (), "minecraft:the_nether": ("DIM-1",),
           "minecraft:the_end": ("DIM1",)}


def children(folder):
    if not os.path.lexists(folder):
        return []
    root = directory(folder)
    if root.is_mount():
        raise Refused("不接受嵌套挂载点")
    start = signature(inspect(root))
    names = sorted(root.iterdir(), key=lambda p: p.name)
    if start != signature(inspect(root)):
        raise Refused("清点时目录发生变化")
    return names


def dimensions(world, declared):
    # Never turn strings from level.dat into filesystem paths.
    found = {}
    for key, parts in VANILLA.items():
        folder = world.joinpath(*parts) / "region"
        if key in declared or not parts or os.path.lexists(folder):
            found[key] = folder

    base = world / "dimensions"

    def visit(folder):
        for path in children(folder):
            inspect(path)
            if not path.is_dir():
                continue
            parts = path.relative_to(base).parts
            if path.name == "region" and len(parts) >= 3:
                key = parts[0] + ":" + "/".join(parts[1:-1])
                if key in found:
                    raise Refused("同一维度有多条区域路径")
                found[key] = path
            elif len(parts) > 32:
                raise Refused("维度路径过深")
            else:
                visit(path)
    visit(base)
    for key in declared:
        found.setdefault(key, None)
    return found


def locations(header, size):
    rows, owners, bad = {}, {}, {}
    for slot, (word,) in enumerate(struct.iter_unpack(">I", header)):
        if not word:
            continue
        offset, count = word >> 8, word & 255
        rows[slot] = (offset, count)
        if offset < 2 or count == 0:
            bad[slot] = "invalid_location"
        elif (offset + count) * SECTOR > size:
            bad[slot] = "outside_region"
        for sector in range(offset, offset + count):
            if sector in owners:
                bad[owners[sector]] = bad[slot] = "overlapping_sectors"
            else:
                owners[sector] = slot
    return rows, bad


def chunk_at(stream, offset, count, x, z):
    stream.seek(offset * SECTOR)
    header = stream.read(5)
    if len(header) != 5:
        raise ValueError("short_chunk")
    size, codec = struct.unpack(">IB", header)
    if not 1 <= size <= count * SECTOR - 4:
        raise ValueError("bad_chunk_size")
    body = stream.read(size - 1)
    if len(body) != size - 1:
        raise ValueError("short_chunk")
    data = Decoder(inflate(body, codec)).root()
    if ("Level" in data or type(data.get("DataVersion")) is not int
            or data["DataVersion"] not in (3465, 3955)):
        raise Unknown("unsupported_chunk_format")
    if (type(data.get("xPos")) is not int or type(data.get("zPos")) is not int
            or data["xPos"] != x or data["zPos"] != z):
        raise ValueError("chunk_coordinates")
    return data


def scan_region(path, consume):
    result = {"file": path.name, "allocated": None, "read": None, "problems": [], "issues": []}
    match = REGION.fullmatch(path.name)
    if not match or "-0" in match.groups():
        result["issues"].append("unrecognized_region_name")
        return result
    rx, rz = map(int, match.groups())
    with reader(path) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size < 2 * SECTOR:
            result["issues"].append("short_region_header")
            return result
        if size % SECTOR:
            result["issues"].append("unaligned_region")
        rows, bad = locations(stream.read(SECTOR), size)
        result.update(allocated=len(rows), read=0)
        for slot, (offset, count) in rows.items():
            x, z = rx * 32 + slot % 32, rz * 32 + slot // 32
            try:
                if slot in bad:
                    raise ValueError(bad[slot])
                data = chunk_at(stream, offset, count, x, z)
            except OSError:
                result["problems"].append({"x": x, "z": z, "reason": "read_failed", "status": "unknown"})
                continue
            except ValueError as exc:
                result["problems"].append({"x": x, "z": z, "reason": str(exc),
                                           "status": "unknown" if isinstance(exc, Unknown) else "bad"})
                continue
            result["read"] += 1
            consume(data)
    return result


def scan_dimension(key, folder, consume):
    result = {"id": key, "status": "not_observed", "regions": [], "chunksRead": None,
              "chunksAllocated": None, "bad": None, "unknown": None, "problemRegions": []}
    if folder is None or not os.path.lexists(folder):
        return result
    for path in children(folder):
        if path.suffix.lower() not in (".mca", ".mcr"):
            continue
        consumed = False

        def forward(data):
            nonlocal consumed
            consumed = True
            consume(data)

        try:
            row = scan_region(path, forward)
        except OSError:
            if consumed:
                raise Refused("读取后无法重新核对区域文件") from None
            row = {"file": path.name, "allocated": None, "read": None, "problems": [],
                   "issues": ["read_failed"]}
        result["regions"].append(row)
        if row["issues"] or row["problems"]:
            result["problemRegions"].append(path.name)
    regions = result["regions"]
    if not regions:
        return result
    result["status"] = "partial" if result["problemRegions"] else "read"
    result["observedRead"] = sum(row["read"] or 0 for row in regions)
    if all(row["allocated"] is not None for row in regions):
        cases = Counter(p["status"] for row in regions for p in row["problems"])
        result.update(chunksRead=result["observedRead"],
                      chunksAllocated=sum(row["allocated"] for row in regions),
                      bad=cases["bad"], unknown=cases["unknown"])
    return result
