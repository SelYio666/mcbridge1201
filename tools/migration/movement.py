"""Observe comparable stacks once for movement hints and per-ID quantity checks."""
from collections import Counter

from .nbt import digest


class Quantity:
    """One registry ID across both snapshots. Attribute digests never leave this index."""

    def __init__(self):
        self.units = [0, 0]
        self.stacks = [0, 0]
        self.variants = Counter()
        self.sizes = Counter()
        self.samples = []
        self.changed_slots = 0

    def add(self, side, count, variant):
        self.units[side] += count
        self.stacks[side] += 1
        self.variants[variant] += count if side else -count
        self.sizes[count] += 1 if side else -1

    def sample(self, ref, group, path, before, after):
        self.changed_slots += 1
        if len(self.samples) < 6:
            self.samples.append({"ref": ref, "group": group, "path": list(path),
                                 "before": before, "after": after})

    def row(self):
        delta = self.units[1] - self.units[0]
        if delta:
            status = "increased" if delta > 0 else "decreased"
        elif any(self.variants.values()):
            status = "attributes"
        elif any(self.sizes.values()):
            status = "repacked"
        else:
            status = "steady"
        return {"before": self.units[0], "after": self.units[1], "delta": delta,
                "beforeStacks": self.stacks[0], "afterStacks": self.stacks[1],
                "status": status, "changedSlots": self.changed_slots, "samples": self.samples}


class MoveIndex:
    """Index both snapshots, including stationary stacks that make an identity ambiguous."""

    def __init__(self):
        self.before = {}
        self.after = {}
        self.quantities = {}
        self.excluded_slots = 0
        self.excluded_groups = 0

    def remember(self, side, item, ref, group, path):
        if item is None:
            return
        index = self.after if side else self.before
        # Quantity is deliberately excluded. Even a different-sized copy blocks a pairing.
        key = (item["id"], digest(item["attributes"]))
        if key in index:
            index[key] = None
        else:
            index[key] = (ref, group, path, item["count"])
        if key[0] not in self.quantities:
            self.quantities[key[0]] = Quantity()
        self.quantities[key[0]].add(side, item["count"], key[1])
        return key, item["count"]

    def observe(self, left, right, ref, group, path):
        items = [item for item in (left, right) if item is not None]
        if any(set(item["flags"]) - {"nested_storage"} for item in items):
            self.excluded_slots += 1
            return
        if any("inner" in item or "nested_storage" in item["flags"] for item in items):
            # Compare contents only when both parents are readable at the same path.
            if (not left or not right or left["id"] != right["id"]
                    or any(item.get("inner", {}).get("state") != "read" for item in items)):
                self.excluded_slots += 1
                return
            a, b = ({s["slot"]: s for s in item["inner"]["items"]} for item in items)
            for slot in sorted(a.keys() | b.keys()):
                self.observe(a.get(slot), b.get(slot), ref, group, (*path, slot))
            return
        before = self.remember(0, left, ref, group, path)
        after = self.remember(1, right, ref, group, path)
        if before != after:
            for name in {item["id"] for item in items}:
                self.quantities[name].sample(ref, group, path,
                                             left["count"] if left and left["id"] == name else 0,
                                             right["count"] if right and right["id"] == name else 0)

    def balance(self, local, known_seeds):
        summary = dict.fromkeys(("decreased", "increased", "attributes", "repacked", "steady"), 0)
        rows = []
        for number, (name, quantity) in enumerate(self.quantities.items(), 1):
            row = quantity.row()
            row["label"] = f"I{number:04d}"
            if local:
                row["id"] = name
            summary[row["status"]] += 1
            rows.append(row)
        state = "observed" if rows else "no_data"
        return {"scope": "comparable_slots", "state": state if known_seeds else "unknown_seed",
                "excludedGroups": self.excluded_groups, "excludedSlots": self.excluded_slots,
                "summary": summary, "rows": rows}

    def candidates(self, local):
        def endpoint(record):
            ref, group, path, _ = record
            return {"ref": ref, "group": group, "path": list(path)}

        for key, source in self.before.items():
            target = self.after.get(key)
            if not source or not target or source == target or source[3] != target[3]:
                continue
            move = {"source": endpoint(source), "target": endpoint(target), "count": source[3]}
            if local:
                move["id"] = key[0]
            yield move
