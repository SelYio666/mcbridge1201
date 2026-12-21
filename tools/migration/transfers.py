"""Conservative transfer hints for recovery. Never infer identity from item IDs."""
from collections import Counter

from .audit import Audit
from .files import Refused
from .nested import walk


def observed(world, wanted):
    audit = Audit(world, set())
    stacks = {}
    gaps = Counter(audit.gaps())
    for group, (_, items) in audit.groups.items():
        for outer in items or ():
            for path, item in walk(outer):
                if "inner" in item and item["inner"]["state"] != "read":
                    gaps["unread_inner"] += 1
                if item["id"] in wanted:
                    stacks[group, (outer["slot"], *path), item["id"]] = item["count"]
    return stacks, dict(gaps)


def gains(old, new):
    """Only an increase at the same physical path matters. Do not net out other losses."""
    result = {}
    for key in sorted(new):
        delta = new[key] - old.get(key, 0)
        if delta > 0:
            group, path, name = key
            row = result.setdefault(name, {"count": 0, "locations": 0, "first": (group, path)})
            row["count"] += delta
            row["locations"] += 1
    return result


def location(group, path):
    if group[0] == "container":
        place = f"{group[1]} {group[2]}"
    else:
        place = "玩家随身物品" if group[0] == "Inventory" else "玩家末影箱"
    return place + " 槽位 " + " → ".join(map(str, path))


def check(roots, changes):
    # Drawer edits never add a stack. A bare or legacy-only destination has
    # no readable current inner stacks, so it cannot contribute a positive delta.
    wanted = {row["item"]["id"] for change in changes for row in change.get("contents", ())}
    if not wanted:
        return {"scope": "attributes_only", "itemTypes": 0}
    (old, left), (new, right) = (observed(root, wanted) for root in roots)
    found = gains(old, new)
    if found:
        examples = []
        for name in sorted(found)[:3]:
            hit = found[name]
            examples.append(f"{name} 在 {hit['locations']} 个位置共增加 {hit['count']} 件，"
                            f"请先核对 {location(*hit['first'])}。")
        raise Refused(f"疑似转存，已暂停整批恢复。{len(found)} 种待恢复物品在其他可读槽位增加。"
                      + "".join(examples) + "分堆或新获得同类物品也可能触发提示。"
                      "请改用紧邻升级前后的备份，不要删除现有物品。")
    return {"scope": "readable_slots", "itemTypes": len(wanted),
            "oldGaps": left, "upgradedGaps": right}
