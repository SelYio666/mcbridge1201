"""Compare stored loot references. Never evaluate a table or infer its contents."""
from collections import Counter

from .world import IDENTIFIER

LABELS = {
    "same": "表名和种子字段相同",
    "unseeded": "表名相同，双方均未记录种子",
    "changed": "表名或种子字段变化",
    "source_only": "仅在来源看到战利品表容器",
    "target_only": "仅在目标看到战利品表容器",
    "items_to_table": "来源有物品列表，目标仅见战利品表",
    "table_to_items": "来源有战利品表，目标有物品列表",
    "invalid": "战利品字段异常或与物品列表并存",
    "unverified": "另有读取缺口或记录冲突",
}


def reference(block):
    """Retain the seed only in memory. Missing, zero and malformed have distinct meanings."""
    table = block["LootTable"]
    seed = block.get("LootTableSeed")
    if ("Items" in block or not isinstance(table, str) or not IDENTIFIER.fullmatch(table)
            or ("LootTableSeed" in block and (type(seed) is not int
                or getattr(block, "kinds", {}).get("LootTableSeed") != 4))):
        return {"kind": "invalid"}
    return {"kind": "table", "table": table, "seed": seed}


def compare_refs(left, right, first, last, flags, local):
    if left is None and right is None:
        return None

    def describe(ref, group):
        if ref is None:
            return {"kind": "missing" if group is None else "items" if group[1] is not None else "unknown"}
        public = {"kind": ref["kind"]}
        if local:
            public["container"] = group[0]
        if ref["kind"] == "table":
            public["seedPresent"] = ref["seed"] is not None
            if local:
                public["table"] = ref["table"]
        return public

    source, target = describe(left, first), describe(right, last)
    kinds = (source["kind"], target["kind"])
    changes = []
    if flags - {"unreadable_or_conflict", "group_not_found", "source_not_found"}:
        state = "unverified"
    elif "invalid" in kinds:
        state = "invalid"
    elif kinds == ("table", "table"):
        changes = [field for field in ("table", "seed") if left[field] != right[field]]
        state = "changed" if changes else "unseeded" if left["seed"] is None else "same"
    else:
        state = {("missing", "table"): "target_only", ("table", "missing"): "source_only",
                 ("items", "table"): "items_to_table", ("table", "items"): "table_to_items"}.get(
                     kinds, "unverified")
    return {"status": state, "source": source, "target": target, "changes": changes,
            "stockedToTable": state == "items_to_table" and bool(first[1])}


def summary(rows):
    counts = Counter()
    stocked = 0
    tables = {}
    for row in rows:
        if "loot" in row:
            record = row["loot"]
            counts[record["status"]] += 1
            stocked += record["stockedToTable"]
            for side in ("source", "target"):
                ref = record[side]
                if "table" in ref:
                    key = (ref["container"], ref["table"])
                    totals = tables.setdefault(key, {"container": key[0], "table": key[1], "source": 0, "target": 0})
                    totals[side] += 1
    result = {"groups": sum(counts.values()), "counts": dict(counts), "stockedToTable": stocked}
    if tables:
        result["references"] = list(tables.values())
    return result
