"""Offer reviewed slots from the current local comparison, never client-supplied paths."""
from pathlib import Path
import secrets

from . import desktop, difference, drawers, files, recovery
from .recovery_items import EQUIPMENT, OUTER_ITEMS, require


def drawer_candidate(row):
    """A possible missing attribute record. Preview verifies the actual typed layout."""
    left, right = row["before"], row["after"]
    return (row["fromType"] == row["toType"] == drawers.ENTITY
            and row["location"]["targetBlock"] == drawers.BLOCK
            and row["status"] == "changed" and not row["flags"]
            and left["id"] in EQUIPMENT and left["fields"].get("enchants")
            and right["fields"] == {"name": None, "damage": 0, "enchants": {},
                                    "stored": {}, "custom": {}})


def candidates(diff):
    if (diff["mode"] != "local" or diff["source"]["dataVersion"] != 3465
            or diff["target"]["dataVersion"] != 3955):
        return []
    result = []
    for row in diff["rows"]:
        pos = row["location"]
        inside = row.get("inner", {})
        before, after = row["before"], row["after"]
        if (row["group"] != "container" or pos["dimension"] != "minecraft:overworld"
                or not before or not after or before["id"] != after["id"]
                or before["count"] != 1 or after["count"] != 1):
            continue
        if drawer_candidate(row):
            result.append({"slot": [*pos["position"], row["slot"]], "id": before["id"],
                           "chest": drawers.ENTITY, "drawer": True,
                           "observed": [before["recordSha256"], after["recordSha256"]]})
            continue
        if (row["fromType"] not in recovery.CHESTS or row["fromType"] != row["toType"]
                or pos["targetBlock"] != row["toType"] or row["flags"] != ["nested_storage"]
                or before["id"] not in OUTER_ITEMS
                or inside.get("source") != "read"
                or not (row.get("innerRisk") == "unread" or inside["target"] == "legacy_only")):
            continue
        result.append({"slot": [*pos["position"], row["slot"]], "id": before["id"],
                       "legacy": inside["target"] == "legacy_only", "chest": row["fromType"],
                       "observed": [before["recordSha256"], after["recordSha256"]]})
    return result


def rechecked(rows, selected):
    """Count each selected location once, with a separate criterion for direct drawer slots."""
    matched = {}
    for row in rows:
        location = row.get("location", {})
        if row.get("group") != "container" or location.get("dimension") != "minecraft:overworld":
            continue
        pos = location.get("position")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3 or type(row.get("slot")) is not int:
            continue
        key = (*pos, row["slot"])
        if key in selected:
            matched[key] = None if key in matched else row
    counts = {"drawer": 0, "inner": 0}
    for key, row in matched.items():
        if row is None:
            continue
        if selected[key] == "drawer":
            if (row.get("status") == "aligned" and row.get("flags") == []
                    and row.get("fromType") == row.get("toType") == drawers.ENTITY
                    and row["location"].get("targetBlock") == drawers.BLOCK):
                counts["drawer"] += 1
        elif (selected[key] == "inner" and row.get("flags") == ["nested_storage"]
              and row.get("inner", {}).get("state") == "aligned"):
            counts["inner"] += 1
    return counts


class Session:
    def __init__(self, plan, data, result, diff):
        roots = [Path(plan[key]["path"]) for key in ("source", "target")]
        source, target = roots
        if "receipt" in result:
            source = Path(result["receipt"]["copies"]["baseline"])
            roots.append(Path(plan["workspace"]))
        self.protected = roots
        self.worlds = source / data["source"], target / data["target"]
        self.markers = diff["placeholderRules"]
        self.choices = candidates(diff)
        self.preview = None

    def start(self, data):
        self.preview = None
        indexes = data.get("indexes")
        require(isinstance(indexes, list) and 1 <= len(indexes) <= 64
                and all(type(i) is int and 0 <= i < len(self.choices) for i in indexes)
                and len(set(indexes)) == len(indexes), "请选择本次报告中的 1 至 64 个不同槽位")
        return sorted(indexes)

    def consume(self, data):
        preview = self.preview
        require(preview and data.get("ticket") == preview["ticket"] and data.get("confirm") is True
                and set(data) == {"ticket", "confirm", "report"}, "请重新预览并确认物品未转存")
        self.preview = None
        return preview

    def plan(self, indexes, output):
        folder = desktop.workspace(output, self.protected, "rescue")
        observed = {tuple(self.choices[i]["slot"]): self.choices[i]["observed"] for i in indexes}
        job = recovery.recover(*self.worlds, list(observed), observed=observed)
        self.preview = {"ticket": secrets.token_urlsafe(20), "indexes": indexes, "pin": job["pin"],
                        "workspace": str(folder), "changes": job["plan"]["changes"],
                        "transferCheck": job["plan"]["transferCheck"]}
        return self.preview

    def apply(self, preview, progress):
        folder = files.destination(preview["workspace"], self.protected)
        slots = [tuple(row["slot"]) for row in preview["changes"]]
        report = recovery.recover(*self.worlds, slots, folder, preview["pin"])
        ready = folder / "ready"
        result = {"ready": str(ready), "count": len(slots), "fingerprint": report["plan"]["result"]}
        try:
            progress("副本已生成，正在用旧档重新核对库存")
            diff = desktop.compare(self.worlds[0], ready, placeholders=self.markers, local=True)
            for world, key in ((self.worlds[0], "old"), (ready, "result")):
                require(files.fingerprint(files.inventory(world)[0]) == report["plan"][key],
                        "复查时存档发生变化")
            selected = {tuple(row["slot"]): "drawer" if row["target"] == "drawer" else "inner"
                        for row in report["plan"]["changes"]}
            counts = rechecked(diff["rows"], selected)
            docs = {"rechecked.json": desktop.as_json(diff), "rechecked.html": difference.html(diff)}
            result.update(aligned=sum(counts.values()), inner=diff["inner"],
                          drawerCount=list(selected.values()).count("drawer"), drawerAligned=counts["drawer"],
                          unread=diff["innerRisk"]["unread"], legacy=diff["legacyConflicts"])
            return result, docs
        except Exception as exc:
            result["error"] = "副本已生成，但自动对比未完成。请独立复查。" + desktop.explain(exc)
            return result, {}
