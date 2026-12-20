"""Pair directly observable inventories by identity and location, never by item name alone."""
from collections import Counter

from .attributes import risks
from .audit import Audit
from .files import Refused, directory, disjoint
from .world import CONTAINERS, IDENTIFIER

FIELDS = ("name", "damage", "enchants", "stored", "custom")
ACTIONS = {
    "aligned": "抽查原位置，存盘重启后再核对实际使用。",
    "changed": "保留原件，在独立副本检查移位、字段改写和实际取用。",
    "placeholder": "保留旧环境与快照，恢复原模组后再核对能否取回。",
    "unverified": "先补齐读取缺口或解决记录冲突，再在副本里复查。",
    "added": "核对目标新增内容的来源，不能用来抵消原位置差异。",
}


def summary(audit, local):
    dimensions = []
    for i, dim in enumerate(audit.report["dimensions"], 1):
        row = {"label": dim["id"] if local else f"D{i}", "status": dim["status"],
               "regionFiles": len(dim["regions"]), "allocated": dim["chunksAllocated"],
               "read": dim["chunksRead"], "observedRead": dim.get("observedRead"),
               "problemRegions": len(dim["problemRegions"])}
        if local:
            row["issues"] = [r for r in dim["regions"] if r["issues"] or r["problems"]]
        dimensions.append(row)
    result = {"dataVersion": audit.version, "dimensions": dimensions, "gaps": audit.gaps(),
              "players": len(audit.report["players"])}
    if local:
        result.update(otherBlockEntities=dict(audit.unknown), playerProblems=audit.report["playerProblems"],
                      containerProblems=audit.report["containerProblems"])
    return result


def details(item, local):
    if item is None:
        return None
    values = item["attributes"]
    if local:
        return {"id": item["id"], "count": item["count"], "fields": values,
                "recordSha256": item["recordSha256"]}
    # Allow-list shared fields. Never emit arbitrary registry strings, text, keys or hashes.
    result = {"count": item["count"]}
    if values:
        result["fields"] = {"named": values["name"] is not None, "damage": values["damage"],
                            "enchantCount": len(values["enchants"]), "storedCount": len(values["stored"]),
                            "customCount": len(values["custom"])}
    return result


def compare_item(left, right, flags):
    changes = []
    if left is None or right is None:
        changes.append("not_here" if right is None else "new_here")
    else:
        if left["id"] != right["id"]:
            changes.append("id")
        if left["count"] != right["count"]:
            changes.append("count")
        a, b = left["attributes"], right["attributes"]
        if a and b:
            changes.extend(field for field in FIELDS if a[field] != b[field])
    for item in (left, right):
        if item:
            flags.update(item["flags"])
    if "placeholder" in flags:
        return "placeholder", changes
    if flags:
        return "unverified", changes
    if left is None:
        return "added", changes
    return ("changed" if changes else "aligned"), changes


def compare_group(key, old, new):
    a, b = old.groups.get(key), new.groups.get(key)
    flags = set()
    if key[0] == "container":
        _, dim, pos = key
        chunk = (dim, pos[0] // 16, pos[2] // 16)
        if chunk not in old.observed or chunk not in new.observed:
            flags.add("chunk_not_read")
        if chunk in new.unconverted or chunk in old.unconverted:
            flags.add("old_chunk")
        state = new.states.get(key)
        for value in (a[0] if a else None, b[0] if b else None, state):
            if value:
                # A placed shulker box exposes its slots. An item containing one does not.
                flags.update(risks(value) - {"nested_storage"})
                if value in new.placeholders:
                    flags.add("placeholder")
        # A missing block entity alone does not establish what replaced the container.
        if (not flags and a and a[1] and not b
                and state in ("minecraft:air", "minecraft:cave_air", "minecraft:void_air")):
            flags.add("target_air")
        if a and b and a[0] != b[0]:
            flags.add("container_changed")
        if b and state:
            same_namespace = state.partition(":")[0] == b[0].partition(":")[0]
            colored_box = b[0] == "minecraft:shulker_box" and state.endswith("_shulker_box")
            if not same_namespace or (b[0] in CONTAINERS and state != b[0] and not colored_box):
                flags.add("block_state_conflict")
    elif key[1] in old.older_players or key[1] in new.older_players:
        flags.add("old_player")
    if any(record and record[1] is None for record in (a, b)):
        flags.add("unreadable_or_conflict")
    if not b:
        flags.add("group_not_found")
    if not a:
        flags.add("source_not_found")
    before = {item["slot"]: item for item in (a[1] if a else None) or []}
    after = {item["slot"]: item for item in (b[1] if b else None) or []}
    if flags or not (before or after):
        result = "placeholder" if "placeholder" in flags else "unverified" if flags else "aligned"
        yield None, result, [], flags, None, None
        return
    for slot in sorted(before.keys() | after.keys()):
        left, right = before.get(slot), after.get(slot)
        blockers = set()
        status, fields = compare_item(left, right, blockers)
        yield slot, status, fields, blockers, left, right


def compare(source, target, *, placeholders=(), local=False):
    source, target = directory(source), directory(target)
    disjoint(source, target)
    if not all(IDENTIFIER.fullmatch(key) for key in placeholders):
        raise Refused("占位标识应为完整的命名空间和注册名")
    old = Audit(source, set(placeholders))
    new = Audit(target, set(placeholders), old.groups)
    known_seeds = type(old.seed) is int and type(new.seed) is int
    if known_seeds and old.seed != new.seed:
        raise Refused("世界种子不同，拒绝把两个存档当成同一世界比较")
    rows = []
    counts = Counter()
    coverage = {name: {"observed": 0, "checked": 0} for name in
                ("container", "Inventory", "EnderItems", "sourceStacks")}
    for index, key in enumerate(sorted(old.groups.keys() | new.groups.keys()), 1):
        group = key[0]
        reference = f"G{index:04d}"
        if group == "container":
            where = {"dimension": key[1], "position": key[2], "targetBlock": new.states.get(key)}
        else:
            where = {"actorSha256": key[1]}
        first = old.groups.get(key)
        last = new.groups.get(key)
        if first:
            coverage[group]["observed"] += 1
            coverage["sourceStacks"]["observed"] += len(first[1] or [])
        group_checked = True
        for slot, status, fields, flags, left, right in compare_group(key, old, new):
            counts[status] += 1
            if status in ("unverified", "placeholder"):
                group_checked = False
            elif left and right and left["id"] == right["id"]:
                coverage["sourceStacks"]["checked"] += 1
            row = {"ref": reference, "group": group, "slot": slot, "status": status,
                   "changes": fields, "flags": sorted(flags), "action": ACTIONS[status],
                   "before": details(left, local), "after": details(right, local)}
            if "target_air" in flags:
                row["action"] = "暂停升级，保留原档。在副本核对内容模组是否缺失、物品是否移位，再决定是否继续。"
            if slot is None:
                row["observedStackCounts"] = [len(r[1]) if r and r[1] is not None else None
                                              for r in (first, last)]
            if local:
                row["location"] = where
                row["fromType"] = first[0] if first else None
                row["toType"] = last[0] if last else None
            rows.append(row)
        if first and group_checked:
            coverage[group]["checked"] += 1
    source_info, target_info = summary(old, local), summary(new, local)
    return {"schema": "mcbridge.compare/1", "mode": "local" if local else "redacted",
            "source": source_info, "target": target_info, "seedCheck": "same" if known_seeds else "unknown",
            "placeholderRules": sorted(set(placeholders)) if local else len(set(placeholders)),
            "totals": {name: counts[name] for name in ACTIONS}, "coverage": coverage,
            "stockedAtAir": sum("target_air" in row["flags"] for row in rows),
            "rows": rows, "scope": "observed_direct_slots_only", "worldRetention": None,
            "limits": ["static_only", "hidden_runtime_placeholders", "unscanned_private_storage",
                       "no_world_identity_proof", "no_gameplay_guarantee"]}
