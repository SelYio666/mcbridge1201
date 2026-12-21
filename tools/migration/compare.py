"""Pair directly observable inventories by identity and location, never by item name alone."""
from collections import Counter

from . import electric, furnace_line, kiln, loot

from .attributes import risks
from .audit import Audit
from .files import Refused, directory, disjoint
from .nested import walk
from .movement import MoveIndex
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


def compare_inner(left, right, local):
    """Compare recognized main slots only. Never fold old custom data into a current bag."""
    inner = [(s or {}).get("inner") for s in (left, right)]
    if not any(inner):
        return None
    states = [s["state"] if s else "unknown" for s in inner]
    result = {"state": "unknown", "source": states[0], "target": states[1], "rows": []}
    if (states != ["read", "read"] or left["id"] != right["id"]
            or any(set(s["flags"]) - {"nested_storage"} for s in (left, right))):
        return result
    result["state"] = "aligned"
    groups = [{s["slot"]: s for s in store["items"]} for store in inner]
    for slot in sorted(groups[0].keys() | groups[1].keys()):
        a, b = (g.get(slot) for g in groups)
        state, changes = compare_item(a, b, set())
        child = compare_inner(a, b, local)
        if child is not None:
            # The outer item's format may differ even with equal main slots.
            state = "unverified"
        if state in ("unverified", "placeholder"):
            result["state"] = "unknown"
        elif state != "aligned" and result["state"] != "unknown":
            result["state"] = "changed"
        entry = {"slot": slot, "status": state, "changes": changes,
                 "before": details(a, local), "after": details(b, local)}
        if child is not None:
            entry["inner"] = child
        result["rows"].append(entry)
    return result


def backpack_record(store, path, local):
    """Two independent fields on the target item, never a source/target comparison."""
    def describe(item):
        if item is None:
            return None
        return {k: item[k] for k in (("id", "count") if local else ("count",))}

    old, new = store["legacy"], store["current"]
    result = {"path": list(path), "state": store["state"],
              "legacy": len(old) if old is not None else None,
              "current": len(new) if new is not None else None,
              "overlap": len(old.keys() & new.keys()) if old is not None and new is not None else None,
              "rows": []}
    for slot in sorted((old or {}).keys() | (new or {}).keys()):
        a, b = (old or {}).get(slot), (new or {}).get(slot)
        changes = [k for k in ("id", "count") if a and b and a[k] != b[k]]
        result["rows"].append({"slot": slot, "legacy": describe(a), "current": describe(b), "changes": changes})
    return result


def target_records(items, local):
    for root in items:
        for path, item in walk(root):
            store = item.get("inner")
            if store and store["state"] in ("legacy_only", "dual"):
                yield backpack_record(store, (root["slot"], *path), local)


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
                # Placed boxes expose direct slots. Item-form boxes are checked separately.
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


def missing_at_slot(row):
    """Only a paired, readable inventory can establish absence at a direct slot."""
    return (row["slot"] is not None and row["before"] is not None and row["after"] is None
            and row["status"] in ("changed", "unverified") and row["changes"] == ["not_here"]
            and not set(row["flags"]) - {"nested_storage"})


def mark_missing(rows, moves):
    relocated = {(m["source"]["ref"], m["source"]["path"][0]) for m in moves
                 if len(m["source"]["path"]) == 1}
    counts = {"total": 0, "nested": 0, "possibleMoves": 0}
    for row in rows:
        if not missing_at_slot(row):
            continue
        row["missingAtSlot"] = True
        counts["total"] += 1
        counts["nested"] += int("nested_storage" in row["flags"])
        if (row["ref"], row["slot"]) in relocated:
            counts["possibleMoves"] += 1
            row["possibleMove"] = True
            row["action"] = "可能移位。请在副本中核对新旧槽位和实际取用。"
        else:
            row["action"] = "暂停升级，保留原档。在副本中检查物品是否移位，并核对相关模组和容器内容。"
    return counts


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
    moves = MoveIndex()
    furnaces = []
    kilns = []
    counts = Counter()
    coverage = {name: {"observed": 0, "checked": 0} for name in
                ("container", "Inventory", "EnderItems", "sourceStacks")}
    for index, key in enumerate(sorted(old.groups.keys() | new.groups.keys()), 1):
        group = key[0]
        reference = f"G{index:04d}"
        if key in old.kilns or key in new.kilns:
            kilns.append(kiln.compare(key, reference, old, new, known_seeds, local))
        if key in old.power or key in new.power:
            furnaces.append(electric.compare(key, reference, old, new, known_seeds, local))
            if key in old.lines or key in new.lines:
                furnaces[-1]["line"] = furnace_line.compare(old.lines.get(key), new.lines.get(key),
                                                           furnaces[-1]["delta"] is not None)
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
            if known_seeds and slot is not None:
                moves.observe(left, right, reference, group, (slot,))
            elif known_seeds and status in ("placeholder", "unverified"):
                moves.excluded_groups += 1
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
            inside = compare_inner(left, right, local)
            if inside is not None:
                row["inner"] = inside
                row["action"] = "主仓与外层分开判断。请在副本打开并试取物品，保存重启后复查。"
                if (left and right and left["id"] == right["id"] and flags == {"nested_storage"}
                        and inside["source"] == "read" and left["inner"]["items"]):
                    if inside["target"] == "unknown":
                        row["innerRisk"] = "unread"
                    elif inside["target"] == "read" and not right["inner"]["items"]:
                        row["innerRisk"] = "empty"
                    if "innerRisk" in row:
                        row["sourceInnerStacks"] = len(left["inner"]["items"])
                        row["action"] = "暂停升级。外层仍在，请在旧版副本取出主仓物品，再测试升级和重启。"
            # Inspect target records even if the source item moved or the group cannot be paired.
            targets = [right] if right else []
            if slot is None and last:
                targets = last[1] or []
            records = list(target_records(targets, local))
            if records:
                row["backpackRecords"] = records
                row["action"] = "暂停升级。先保留旧档，核对旧字段与实际主仓，避免写回覆盖。"
            if slot is None:
                row["observedStackCounts"] = [len(r[1]) if r and r[1] is not None else None
                                              for r in (first, last)]
                evidence = loot.compare_refs(old.loot.get(key), new.loot.get(key), first, last, flags, local)
                if evidence:
                    row["loot"] = evidence
                    if evidence["stockedToTable"]:
                        row["action"] = "暂停升级。备份两端，在副本核对原物品去向，避免直接开箱写回。"
                    elif evidence["status"] not in ("invalid", "unverified"):
                        row["action"] = "保留原件，核对模组和数据包。仅在独立副本中开箱验证。"
            if local:
                row["location"] = where
                row["fromType"] = first[0] if first else None
                row["toType"] = last[0] if last else None
            rows.append(row)
        if first and group_checked:
            coverage[group]["checked"] += 1
    source_info, target_info = summary(old, local), summary(new, local)
    records = [(row["ref"], store) for row in rows for store in row.get("backpackRecords", ())]
    candidates = list(moves.candidates(local))
    missing = mark_missing(rows, candidates)
    deltas = [r["line"]["delta"] for r in furnaces if "line" in r]
    return {"schema": "mcbridge.compare/1", "mode": "local" if local else "redacted",
            "source": source_info, "target": target_info, "seedCheck": "same" if known_seeds else "unknown",
            "placeholderRules": sorted(set(placeholders)) if local else len(set(placeholders)),
            "totals": {name: counts[name] for name in ACTIONS}, "coverage": coverage,
            "possibleMoves": candidates, "missingSlots": missing,
            "quantityBalance": moves.balance(local, known_seeds),
            "lootTables": loot.summary(rows),
            "kilns": {"rows": kilns, "summary": {
                state: sum(row["status"] == state for row in kilns)
                for state in ("fewer", "same", "more", "unverified")}},
            "furnaceLines": {"observed": len(deltas), "unverified": deltas.count(None),
                             "decreased": sum(d is not None and d < 0 for d in deltas),
                             "increased": sum(d is not None and d > 0 for d in deltas),
                             "same": deltas.count(0)},
            "electricFurnaces": {"rows": furnaces, "summary": {
                state: sum(row["status"] == state for row in furnaces)
                for state in ("same", "changed", "unverified")}},
            "stockedAtAir": sum("target_air" in row["flags"] for row in rows),
            "innerRisk": {key: sum(r.get("innerRisk") == key for r in rows) for key in ("unread", "empty")},
            "legacyConflicts": len({(ref, store["path"][0]) for ref, store in records}),
            "conflictingSlots": sum(bool(r["changes"]) for _, store in records for r in store["rows"]),
            "inner": {k: sum(r.get("inner", {}).get("state") == k for r in rows)
                      for k in ("aligned", "changed", "unknown")},
            "rows": rows, "scope": "observed_direct_slots_only", "worldRetention": None,
            "limits": ["static_only", "hidden_runtime_placeholders", "unscanned_private_storage",
                       "no_world_identity_proof", "no_gameplay_guarantee"]}
