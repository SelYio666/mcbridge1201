"""Optional observations collected during a normal read-only world scan."""
from collections import Counter, defaultdict
import struct

from .attributes import attributes, risks
from . import drawers, electric, furnace_line, kiln
from .nested import attach
from .loot import reference
from .world import scan_world, slots


def palette_entry(chunk, pos):
    """Look up one expected cell. A palette entry alone is not evidence of a placeholder."""
    x, y, z = pos
    sections = chunk.get("sections")
    if not isinstance(sections, list):
        return None
    matching = [s for s in sections if isinstance(s, dict) and s.get("Y") == y // 16]
    if len(matching) != 1:
        return None
    states = matching[0].get("block_states", {})
    palette = states.get("palette") if isinstance(states, dict) else None
    if not isinstance(palette, list) or not 1 <= len(palette) <= 4096:
        return None
    index = 0
    if len(palette) > 1:
        bits = max(4, (len(palette) - 1).bit_length())
        per = 64 // bits
        data = states.get("data")
        if (not isinstance(data, tuple) or data[0] != 12
                or len(data[1]) != 8 * ((4096 + per - 1) // per)):
            return None
        cell = (y % 16) * 256 + (z % 16) * 16 + x % 16
        word, offset = divmod(cell, per)
        value, = struct.unpack_from(">Q", data[1], word * 8)
        index = (value >> (offset * bits)) & ((1 << bits) - 1)
    if index >= len(palette) or not isinstance(palette[index], dict):
        return None
    return palette[index]


def block_state(chunk, pos):
    name = (palette_entry(chunk, pos) or {}).get("Name")
    return name if isinstance(name, str) else None


def drawer_items(block, version, audit):
    """Extended Drawers four-compartment record. Amount is not a vanilla byte count."""
    entries = block.get("items")
    if not isinstance(entries, list) or len(entries) != 4:
        raise ValueError("unknown_drawer_layout")
    stacks = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("item"), dict):
            raise ValueError("unknown_drawer_record")
        obj = entry["item"]
        if not isinstance(obj.get("item"), str) or type(entry.get("amount")) is not int:
            raise ValueError("invalid_drawer_amount")
        if any(entry.get(k) for k in ("voiding", "duping", "locked", "hidden")):
            raise ValueError("special_drawer")
        if any(entry.get(k, {"item": "minecraft:air"}) != {"item": "minecraft:air"}
               for k in ("capacityUpgrade", "limiter")):
            raise ValueError("special_drawer")
        if set(obj) & {"Slot", "Count", "count", "id"}:
            raise ValueError("unknown_drawer_record")
        if obj == {"item": "minecraft:air"} and entry["amount"] == 0:
            continue
        stacks.append(drawers.stack(obj, entry["amount"], index, version))
    return slots(stacks, range(4), version, audit)


class Audit:
    def __init__(self, world, placeholders, expected=(), *, keep_positions=False):
        self.placeholders = placeholders
        self.targets = defaultdict(list)
        self.states = {}
        self.extra = {}
        self.kilns = {}
        self.power = {}
        self.lines = {}
        self.loot = {}
        self.unknown = Counter()
        self.unknown_positions = {}
        self.keep_positions = keep_positions
        self.unconverted = set()
        self.older_players = set()
        self.observed = set()
        self.groups = {}
        for key in expected:
            if key[0] == "container":
                _, dim, (x, y, z) = key
                self.targets[dim, x // 16, z // 16].append(key)
        self.report = scan_world(world, audit=self)
        for row in self.report["containers"]:
            key = ("container", row["dimension"], tuple(row["pos"]))
            self.groups[key] = (row["id"], row["items"])
        self.groups.update(self.extra)
        for actor in self.report["players"]:
            for part in ("Inventory", "EnderItems"):
                key = (part, actor["actorSha256"])
                self.groups[key] = (part, actor[part])

    def level(self, version, settings):
        self.version = version
        self.seed = settings.get("seed")

    def fields(self, obj, version):
        result = attributes(obj, version, self.placeholders)
        attach(result, obj, version, self.placeholders)
        return result

    def chunk(self, dim, chunk):
        key = (dim, chunk["xPos"], chunk["zPos"])
        self.observed.add(key)
        if chunk["DataVersion"] != self.version:
            self.unconverted.add(key)
        for group in self.targets.get(key, ()):
            state = block_state(chunk, group[2])
            if state:
                self.states[group] = state

    def loot_table(self, dim, pos, block):
        self.loot["container", dim, pos] = reference(block)

    def other(self, dim, pos, block, chunk, blocks):
        version = chunk["DataVersion"]
        name = block["id"]
        key = ("container", dim, pos)
        if name == "minecraft:ender_chest":
            return
        if name == kiln.ID:
            items = self.kilns[key] = None
            if version == self.version and name not in self.placeholders:
                try:
                    items, self.kilns[key] = kiln.read(block, version, palette_entry(chunk, pos), self)
                except ValueError:
                    pass
            self.extra[key] = (name, items)
            return
        if name == electric.ID:
            items = self.power[key] = None
            if version == self.version and name not in self.placeholders:
                try:
                    items, self.power[key] = electric.read(block, version, block_state(chunk, pos), self)
                except ValueError:
                    pass
                line = furnace_line.observe(pos, blocks, lambda p: palette_entry(chunk, p) or {},
                                            version, items, self.placeholders)
                if line is not None:
                    self.lines[key] = line
            self.extra[key] = (name, items)
            return
        if name in self.placeholders or "possible_placeholder" in risks(name):
            self.extra[key] = (name, None)
            return
        if name in ("extended_drawers:drawer", "more_chests:iron_chest", "reinfbarrel:copper_barrel"):
            try:
                if name == "extended_drawers:drawer":
                    items = drawer_items(block, version, self)
                else:
                    if "LootTable" in block:
                        raise ValueError("unresolved_loot")
                    items = slots(block.get("Items"), range(128), version, self)
            except ValueError:
                items = None
            self.extra[key] = (name, items)
            return
        self.unknown[name] += 1
        if self.keep_positions:
            self.unknown_positions[key] = name
        if key in self.targets.get((dim, pos[0] // 16, pos[2] // 16), ()):
            self.extra[key] = (name, None)

    def gaps(self):
        report = self.report
        totals = Counter()
        for name, count in self.unknown.items():
            totals["storage_network" if "storage_network" in risks(name) else "other_block_entities"] += count
        for dim in report["dimensions"]:
            if dim["status"] == "not_observed":
                totals["unobserved_dimensions"] += 1
            for region in dim["regions"]:
                if region["issues"]:
                    totals["region_issues"] += 1
                totals["chunk_issues"] += len(region["problems"])
        totals["old_chunks"] = len(self.unconverted)
        totals["player_issues"] = len(report["playerProblems"])
        totals["container_issues"] = len(report["containerProblems"])
        totals["unknown_mod_containers"] = sum(items is None for _, items in self.extra.values())
        return {key: n for key, n in totals.items() if n}
