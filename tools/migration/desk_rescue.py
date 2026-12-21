"""Offer reviewed slots from the current local comparison, never client-supplied paths."""
from pathlib import Path
import secrets

from . import desktop, difference, files, recovery
from .recovery_items import OUTER_ITEMS, require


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
                or row["fromType"] not in recovery.CHESTS or row["fromType"] != row["toType"]
                or pos["targetBlock"] != row["toType"] or row["flags"] != ["nested_storage"]
                or not before or not after or before["id"] not in OUTER_ITEMS
                or before["id"] != after["id"] or before["count"] != 1 or after["count"] != 1
                or inside.get("source") != "read"
                or not (row.get("innerRisk") == "unread" or inside["target"] == "legacy_only")):
            continue
        result.append({"slot": [*pos["position"], row["slot"]], "id": before["id"],
                       "legacy": inside["target"] == "legacy_only", "chest": row["fromType"],
                       "observed": [before["recordSha256"], after["recordSha256"]]})
    return result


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
                        "workspace": str(folder), "changes": job["plan"]["changes"]}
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
            aligned = {(*r["location"]["position"], r["slot"]) for r in diff["rows"]
                       if r["group"] == "container" and r["location"]["dimension"] == "minecraft:overworld"
                       and r.get("inner", {}).get("state") == "aligned"
                       and r["flags"] == ["nested_storage"]}
            docs = {"rechecked.json": desktop.as_json(diff), "rechecked.html": difference.html(diff)}
            result.update(aligned=len(aligned.intersection(slots)), inner=diff["inner"],
                          unread=diff["innerRisk"]["unread"], legacy=diff["legacyConflicts"])
            return result, docs
        except Exception as exc:
            result["error"] = "副本已生成，但自动对比未完成。请独立复查。" + desktop.explain(exc)
            return result, {}
