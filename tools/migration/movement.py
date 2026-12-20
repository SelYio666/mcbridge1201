"""Suggest whole-stack moves without changing slot verdicts or coverage."""
from .nbt import digest


class MoveIndex:
    """Index both snapshots, including stationary stacks that make an identity ambiguous."""

    def __init__(self):
        self.before = {}
        self.after = {}

    @staticmethod
    def remember(index, item, ref, group, path):
        if item is None:
            return
        # Quantity is deliberately excluded. Even a different-sized copy blocks a pairing.
        key = (item["id"], digest(item["attributes"]))
        if key in index:
            index[key] = None
        else:
            index[key] = (ref, group, path, item["count"])

    def observe(self, left, right, ref, group, path):
        items = [item for item in (left, right) if item is not None]
        if any(set(item["flags"]) - {"nested_storage"} for item in items):
            return
        if any("inner" in item or "nested_storage" in item["flags"] for item in items):
            # Compare contents only when both parents are readable at the same path.
            if (not left or not right or left["id"] != right["id"]
                    or any(item.get("inner", {}).get("state") != "read" for item in items)):
                return
            a, b = ({s["slot"]: s for s in item["inner"]["items"]} for item in items)
            for slot in sorted(a.keys() | b.keys()):
                self.observe(a.get(slot), b.get(slot), ref, group, (*path, slot))
            return
        self.remember(self.before, left, ref, group, path)
        self.remember(self.after, right, ref, group, path)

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
