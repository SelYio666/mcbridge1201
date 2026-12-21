"""Local preview orchestration. Inputs are selected explicitly, never guessed from launcher profiles."""
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path
import secrets

from . import difference, mods, preflight, snapshot
from .compare import compare
from .files import Refused, destination, directory, disjoint, inspect, read_json
from .world import IDENTIFIER

LABELS = {"gap": "本地缺口", "unknown": "无法判断", "candidate": "待复核", "native": "原生匹配"}
REASONS = {
    "same_project_pinned_files": "两端索引、文件与版本匹配",
    "no_local_match": "目标目录未找到对应项。请核对目标目录和作者的版本列表。",
    "game_rule_missing": "至少一端未声明游戏版本。请查对应文件的发布说明。",
    "game_rule_unconfirmed": "游戏版本范围不明确。请对照作者列出的支持版本。",
    "loader_rule_unconfirmed": "加载器版本条件待核对。请查看两端清单中的 Fabric Loader 版本。",
    "project_unconfirmed": "缺少同项目文件证据。请核对两端的整合包清单和项目来源。",
    "nonstandard_metadata": "描述文件格式不规范。请核对作者发布的原文件。",
    "ambiguous_target": "存在多个目标候选。请逐一核对项目和模组标识。",
    "project_or_provided_id_only": "仅项目或替代标识匹配。请确认作者是否说明了改名或替代关系。",
    "version_mismatch": "声明的游戏或加载器版本不匹配", "not_fabric": "未识别到 Fabric 描述",
    "unreadable_metadata": "无法读取描述文件。请核对文件是否完整。", "duplicate_id": "标识重复",
    "pack_mismatch": "清单校验不符",
}
NOTES = {"source_empty": "来源无顶层 JAR", "target_empty": "目标无顶层 JAR",
         "source_missing_files": "来源缺少索引中的部分文件", "target_missing_files": "目标缺少索引中的部分文件",
         "source_review_metadata": "部分来源文件的描述需复核", "target_review_metadata": "部分目标文件的描述需复核"}


def absolute(value):
    if not isinstance(value, str):
        raise Refused("请选择一个本地目录")
    path = Path(value.strip().strip('"'))
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\"):
        raise Refused("请使用本机完整路径，不接受网络共享或上级路径")
    return path


def folder(value):
    path = directory(absolute(value))
    if path == path.parent:
        raise Refused("请选择具体目录，不能选择整个磁盘")
    return path


def pack(value):
    if not value:
        return None
    path = absolute(value)
    path = directory(path.parent) / path.name
    inspect(path)
    if not path.is_file() or path.suffix.lower() != ".mrpack":
        raise Refused("请选择 .mrpack 文件")
    return path


def detect(root):
    worlds = []
    def add(path):
        if not os.path.lexists(path):
            return
        directory(path)
        level = path / "level.dat"
        if os.path.lexists(level):
            inspect(level)
            if level.is_file():
                worlds.append(path.relative_to(root).as_posix())

    add(root)
    add(root / "world")
    saves = root if root.name.lower() == "saves" and not worlds else root / "saves"
    if os.path.lexists(saves):
        for child in sorted(directory(saves).iterdir(), key=lambda p: p.name):
            inspect(child)
            if child.is_dir():
                add(child)
    mod_path = root / "mods"
    if os.path.lexists(mod_path):
        mod_path = directory(mod_path)
    elif root.name.lower() == "mods":
        mod_path = root
    else:
        mod_path = None
    if not worlds and mod_path is None:
        raise Refused(f"在 {root.name} 未找到 mods 或世界。请选择实际游戏目录、mods 文件夹或含 level.dat 的世界。")
    return {"path": str(root), "worlds": worlds, "mods": mod_path.relative_to(root).as_posix()
            if mod_path else None}


def workspace(parent, roots, label):
    name = datetime.now().strftime("MCBridge-" + label + "-%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    return destination(folder(parent) / name, roots)


def prepare(data, progress):
    mode = data.get("mode")
    progress("检查路径与文件类型")
    source = folder(data.get("source"))
    if mode == "restore":
        progress("重新计算快照指纹")
        verified = snapshot.verify(source, expect=data.get("pin") or None)
        if verified["operation"] != "create":
            raise Refused("请选择含 job.json 的原始快照工作目录")
        target = workspace(data.get("output"), [source, Path(verified["original"])], "restore")
        tree = read_json(source / "ready" / "snapshot.json")["tree"]
        return {"mode": mode, "source": str(source), "workspace": str(target),
                "files": verified["files"], "bytes": verified["bytes"],
                "treeSha256": verified["treeSha256"], "space": snapshot.space(target.parent, tree, 1)}
    if mode != "check":
        raise Refused("未知任务")
    target = folder(data.get("target"))
    disjoint(source, target)
    if source.samefile(target):
        raise Refused("请分别选择旧版与目标目录")
    a, b = detect(source), detect(target)
    plan = {"mode": mode, "source": a, "target": b,
            "hasMods": a["mods"] is not None and b["mods"] is not None,
            "hasWorlds": bool(a["worlds"] and b["worlds"])}
    plan["hasPreflight"] = bool(a["worlds"] and b["mods"] is not None)
    if not (plan["hasMods"] or plan["hasWorlds"] or plan["hasPreflight"]):
        raise Refused("请选择一对模组目录、一对世界，或旧世界与目标 mods 目录。")
    for side in ("sourcePack", "targetPack"):
        value = pack(data.get(side))
        plan[side] = str(value) if value else None
    if data.get("backup") is True:
        progress("清点旧版文件并估算备份空间")
        target_job = workspace(data.get("output"), [source, target], "backup")
        summary = snapshot.plan(source, target_job)
        plan.update({k: summary[k] for k in ("workspace", "treeSha256", "files", "bytes", "space")})
    return plan


def explain(exc):
    if isinstance(exc, Refused):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return "没有找到所选文件或目录，请检查路径和版本隔离设置。"
    if isinstance(exc, PermissionError):
        return "无法访问文件，请关闭游戏、服务器和同步程序，并核对目录权限。"
    if isinstance(exc, OSError):
        return f"文件操作失败，请核对磁盘空间、路径长度及文件占用。系统错误号 {exc.errno}"
    return "无法解析文件，请核对世界版本、区域文件与整合包清单。"


def validate(plan, data):
    if plan.get("space", {}).get("missingBytes"):
        raise Refused("可用空间不足，请更换输出目录")
    if plan["mode"] == "restore":
        return
    if data.get("preflight") is True:
        if not plan["hasPreflight"] or data.get("source") not in plan["source"]["worlds"]:
            raise Refused("请为升级前预警选择旧世界和目标 mods 目录")
    if data.get("worlds") is True:
        if not plan["hasWorlds"]:
            raise Refused("没有可比较的世界")
        for side in ("source", "target"):
            if data.get(side) not in plan[side]["worlds"]:
                raise Refused("请明确选择两份来自同一快照的世界")
        markers = data.get("markers", [])
        if not isinstance(markers, list) or not all(isinstance(s, str) and IDENTIFIER.fullmatch(s) for s in markers):
            raise Refused("请填写准确的占位注册名，每行一个")
    if data.get("mods") is True and not plan["hasMods"]:
        raise Refused("两个实例需要各有一个 mods 目录")
    if not any(data.get(k) is True for k in ("mods", "worlds", "preflight")) and "workspace" not in plan:
        raise Refused("请选择至少一项检查")


def run(plan, data, progress):
    validate(plan, data)
    report = {"mode": plan["mode"], "errors": []}
    documents = {}
    if plan["mode"] == "restore":
        progress("从快照恢复到全新目录")
        restored = snapshot.materialize(plan["source"], plan["workspace"], restore=True,
                                        expect=plan["treeSha256"])
        progress("校验恢复件，原件不会被覆盖")
        snapshot.verify(plan["workspace"], expect=plan["treeSha256"])
        report["receipt"] = restored
        return report, documents
    source, target = Path(plan["source"]["path"]), Path(plan["target"]["path"])
    if "workspace" in plan:
        progress("创建并校验快照、旧版对照和试验副本")
        job = destination(plan["workspace"], [source, target])
        saved = snapshot.materialize(source, job, expect=plan["treeSha256"])
        progress("重新比对原件与快照")
        snapshot.verify(job, check_source=source, expect=plan["treeSha256"])
        report["receipt"] = saved
        source = Path(saved["copies"]["baseline"])
    if data.get("preflight") is True:
        try:
            result = preflight.scan(source / data["source"], target / plan["target"]["mods"], progress,
                                    local=data.get("preflightLocal") is True)
            preview = preflight.redact(result)
            report["preflight"] = {k: preview[k] for k in ("totals", "incomplete", "target", "inner",
                                                          "furnaces", "furnaceLines", "kilns")}
            documents["preflight.html"] = preflight.html(preview)
            documents["preflight.json"] = as_json(preview)
            if result.get("mode") == "local":
                report["preflight"]["locationCount"] = len(result["locations"])
                documents["preflight-local.html"] = preflight.html(result)
                documents["preflight-local.json"] = as_json(result)
        except mods.ERRORS as exc:
            report["errors"].append("升级前预警未完成。" + explain(exc))
    if data.get("mods") is True:
        progress("核对两个目录的模组文件和版本声明")
        try:
            result = mods.compare_mods(source / plan["source"]["mods"], target / plan["target"]["mods"],
                                       plan["sourcePack"], plan["targetPack"])
            report["mods"] = {"totals": result["totals"], "notes": [NOTES[k] for k in result["notes"]],
                              "files": [len(result[k]["files"]) for k in ("source", "target")]}
            documents["mods.html"] = mod_document(result)
            documents["mods.json"] = as_json(result)
        except mods.ERRORS as exc:
            report["errors"].append("模组清点未完成。" + explain(exc))
    if data.get("worlds") is True:
        progress("逐区块读取两个世界，核对物品属性与未读范围")
        try:
            diff = compare(source / data["source"], target / data["target"],
                           placeholders=data.get("markers", []), local=data.get("local") is True)
            report["world"] = {"mode": diff["mode"], "totals": diff["totals"],
                               "stockedAtAir": diff["stockedAtAir"], "inner": diff["inner"],
                               "missingSlots": diff["missingSlots"], "innerRisk": diff["innerRisk"],
                               "legacyConflicts": diff["legacyConflicts"],
                               "conflictingSlots": diff["conflictingSlots"],
                               "possibleMoveCount": len(diff["possibleMoves"]),
                               "furnaceEnergy": diff["electricFurnaces"]["summary"],
                               "furnaceLines": diff["furnaceLines"],
                               "kilns": diff["kilns"]["summary"],
                               "lootTables": {k: v for k, v in diff["lootTables"].items() if k != "references"},
                               "quantityBalance": {k: v for k, v in diff["quantityBalance"].items() if k != "rows"},
                               "gaps": [diff[k]["gaps"] for k in ("source", "target")]}
            documents["world.html"] = difference.html(diff)
            documents["world.json"] = as_json(diff)
        except mods.ERRORS as exc:
            report["errors"].append("存档对比未完成。" + explain(exc))
    return report, documents


def as_json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)


def mod_document(result):
    rows = []
    for status, title in LABELS.items():
        lines = []
        for item in result["plan"]:
            if item["status"] != status:
                continue
            matches = "<br>".join(escape(s) for s in item["targets"]) or "未找到"
            reason = escape(REASONS.get(item["reason"], "需要复核"))
            lines.append(f"<tr><td>{escape(item['source'])}</td><td>{matches}</td><td>{reason}</td></tr>")
        if lines:
            rows.append(f"<details open><summary>{title} · {len(lines)}</summary>"
                        "<table><thead><tr><th>旧版文件</th><th>目标文件</th><th>依据</th></tr></thead>"
                        f"<tbody>{''.join(lines)}</tbody></table></details>")
    notes = "。".join(NOTES[k] for k in result["notes"])
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>MCBridge · 模组清单</title>
<style>body{{margin:3vw auto;max-width:1040px;padding:16px;font:15px/1.7 'Microsoft YaHei UI',sans-serif;color:#173734}}
details{{margin:24px 0}}summary{{cursor:pointer;font-weight:bold;font-size:18px;color:#006451}}
table{{width:100%;table-layout:fixed;border-collapse:collapse;margin-top:12px}}
td,th{{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #d0deda;overflow-wrap:anywhere}}
th{{background:#ecf4f0}}th:last-child{{width:22%}}</style>
<h1>MCBridge · 模组清单</h1><p>Fabric 1.20.1 → 1.21.1　·　含本机文件名，请在分享前复核。</p>
<p>仅核对所选目录的顶层 JAR。未查找在线新版，也未执行依赖求解或游戏测试。没有双端清单证据时只提供候选。</p>
<p>{notes}</p>{''.join(rows) or '<p>来源中没有可供比较的顶层文件。</p>'}</html>"""
