"""Offline Fabric client dependency checks and isolated, mod-only instance drafts."""
from collections import defaultdict
import hashlib
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import zipfile

from . import files, mods
from .files import Refused
from .regions import children

GAME = "1.21.1"
LIMIT = 256 << 20
MAX_CHILD = 32 << 20
LABELS = {
    "missing": "未找到依赖", "conflict": "版本不符", "breaks": "声明冲突", "unknown": "条件待核对",
    "ambiguous": "多个提供者", "nested": "内嵌组件未读全", "unlisted": "未列入目标清单",
    "metadata": "描述需复核", "unverified": "没有匹配的候选摘要", "preview": "测试版不自动加入",
    "identity": "模组标识或版本声明不符", "duplicate": "文件名、标识或别名重复",
    "accepted": "可加入草稿", "rejected": "依赖或冲突待核对", "invalid": "目标文件或清单异常",
    "absent": "目标清单条目未安装", "server": "仅服务端", "unconfirmed": "未提供目标清单",
    "nested_review": "内嵌组件待核对",
}


def digest(stream, output=None):
    sha = hashlib.sha512()
    while block := stream.read(1 << 20):
        sha.update(block)
        if output is not None:
            output.write(block)
    return sha.hexdigest()


def requirement(rule, actual):
    """Unknown ranges and pre-release installations are never confirmed."""
    if actual is None:
        return "missing"
    if rule == "*" or (isinstance(rule, list) and "*" in rule):
        return "match" if actual else "unknown"
    if isinstance(rule, str) and re.fullmatch(r"(?:>=|<=|=|>|<)?[0-9]{1,4}", rule):
        rule += ".0"
    stable = re.fullmatch(r"(\d+\.\d+(?:\.\d+)?)\+[a-zA-Z0-9._-]+", actual)
    status = mods.matches(rule, stable[1] if stable else actual)
    return "conflict" if status == "mismatch" else status


def components(stream, owner, budget, depth=0):
    """Follow only declared Fabric jars in memory, never extract archive paths."""
    with zipfile.ZipFile(stream) as archive:
        doc = mods.metadata(archive, "fabric.mod.json", set())
        if doc.get("environment") == "server":
            return
        if doc.get("environment", "*") not in ("*", "client"):
            raise ValueError()
        name, version = doc["id"], doc["version"]
        aliases = doc.get("provides", [])
        if (not mods.ID.fullmatch(name) or not isinstance(version, str) or not version
                or not isinstance(aliases, list) or not all(mods.ID.fullmatch(a) for a in aliases)):
            raise ValueError()
        rules = []
        for kind in ("depends", "breaks"):
            group = doc.get(kind, {})
            if not isinstance(group, dict):
                raise ValueError()
            rules.extend((kind, key, value) for key, value in group.items())
        yield {"owner": owner, "id": name, "version": version, "aliases": aliases,
               "rules": rules, "depth": depth}
        nested = doc.get("jars", [])
        if not isinstance(nested, list):
            raise ValueError()
        for entry in nested:
            path = entry["file"]
            info = archive.getinfo(path)
            if (depth >= 4 or info.file_size > min(MAX_CHILD, budget[0]) or budget[1] <= 0
                    or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError()
            budget[0] -= info.file_size
            budget[1] -= 1
            with archive.open(info) as child:
                payload = child.read(MAX_CHILD + 1)
            if len(payload) != info.file_size:
                raise ValueError()
            yield from components(BytesIO(payload), owner, budget, depth + 1)


def inspect_jar(path, budget, allowed=None):
    parts = []
    problem = None
    with files.reader(path) as stream:
        length = os.fstat(stream.fileno()).st_size
        sha = digest(stream)
        entry = {"file": path.name, "size": length, "sha512": sha}
        if allowed is not None and len(allowed.get(sha, [])) != 1:
            return entry, [], "unverified"
        stream.seek(0)
        try:
            parts.extend(components(stream, path.name, budget))
            if not parts:
                problem = "server"
        except (*mods.ERRORS, TypeError, KeyError, AttributeError, NotImplementedError):
            problem = "nested" if parts else "invalid"
    return entry, parts, problem


def dependency_check(parts, loader):
    providers = defaultdict(list)
    for item in parts:
        for name in {item["id"], *item["aliases"]}:
            providers[name].append(item)
    builtins = {"minecraft": GAME, "java": "21.0.0", "fabricloader": loader}
    issues, edges = [], 0
    for part in parts:
        for kind, name, rule in part["rules"]:
            edges += 1
            sources = providers[name]
            versions = {p["version"] for p in sources}
            if name in builtins:
                versions = {builtins[name]} if builtins[name] else {""}
            if not versions and kind == "breaks":
                continue
            results = {requirement(rule, v) for v in versions}
            if len(results) > 1:
                status = "ambiguous"
            else:
                status = next(iter(results), "missing")
                if kind == "breaks":
                    if status == "conflict":
                        continue
                    if status == "match":
                        status = "breaks"
                if status == "match":
                    continue
            if part["depth"] and status in ("missing", "conflict", "breaks"):
                status = "nested_review"
            issues.append({"file": part["owner"], "mod": part["id"], "kind": kind, "name": name,
                           "rule": rule, "actual": sorted(versions), "status": status,
                           "providers": sorted({p["owner"] for p in sources})})
    return edges, issues


def inputs(folder):
    return [p for p in children(folder) if p.suffix.lower() == ".jar"]


def analyze(target, scan, incoming, online, progress):
    loader = scan["target"]["fabricLoader"]
    rows = {r["file"]: r for r in scan["target"]["files"]}
    paths = inputs(target)
    if {p.name for p in paths} != set(rows):
        raise Refused("目标目录已变化，请重新体检")
    budget = [LIMIT, 2048]
    plan, parts, notices, checked = [], [], [], []
    for number, path in enumerate(paths, 1):
        if number == 1 or number % 20 == 0:
            progress(f"复核目标文件和内嵌组件　{number} / {len(paths)}")
        row = rows[path.name]
        entry, found, problem = inspect_jar(path, budget)
        if entry["sha512"] != row.get("sha512"):
            raise Refused("目标文件已变化，请重新体检")
        plan.append(dict(entry, origin="target"))
        parts.extend(found)
        for flag in [problem, "invalid" if row["issue"] else None,
                     "unlisted" if row["pack"] == "unlisted" else None,
                     "metadata" if row.get("warnings") else None]:
            if flag:
                notices.append({"file": path.name, "status": flag})
    for name in scan["target"]["missingFromDirectory"]:
        notices.append({"file": name, "status": "absent"})
    if not loader:
        notices.append({"file": "Fabric Loader", "status": "unconfirmed"})

    # Only the chosen local files whose digests are in this session's lookup qualify.
    allowed = defaultdict(list)
    for r in (online or {}).get("rows", []):
        if "candidate" in r:
            allowed[r["candidate"]["sha512"]].append(r)
    extra = {}
    occupied = {s for p in parts for s in (p["id"], *p["aliases"])}
    names = {n.casefold() for n in rows}
    if incoming:
        progress("核对本地候选文件与发布摘要")
        for path in inputs(incoming):
            entry, found, problem = inspect_jar(path, budget, allowed)
            options = allowed[entry["sha512"]]
            entry.update(origin="candidate", status="unverified")
            checked.append(entry)
            if len(options) != 1:
                continue
            source = options[0]
            entry["project"] = source["project"]
            if source["status"] not in ("release", "same"):
                entry["status"] = "preview"
                continue
            if problem:
                entry["status"] = problem
                continue
            first = found[0]
            game = next((v for k, n, v in first["rules"] if k == "depends" and n == "minecraft"), None)
            ids = {first["id"], *first["aliases"]}
            if (first["id"] != source["mod"] or mods.matches(game, GAME) != "match"
                    or not loader or ids & {"minecraft", "java", "fabricloader"}):
                entry["status"] = "identity"
            elif ids & occupied or path.name.casefold() in names:
                entry["status"] = "duplicate"
            else:
                entry["status"] = "accepted"
                occupied.update(ids)
                names.add(path.name.casefold())
                extra[path.name] = found

    # Reject affected candidates in rounds so a rejected provider cannot satisfy its consumers.
    blocked = []
    while True:
        active = parts + [part for group in extra.values() for part in group]
        edges, issues = dependency_check(active, loader)
        remove = set()
        for issue in issues:
            involved = {issue["file"]}
            if issue["kind"] == "breaks" or issue["status"] == "ambiguous":
                involved.update(issue["providers"])
            if involved & extra.keys():
                blocked.append(issue)
                remove.update(involved & extra.keys())
        if not remove:
            break
        for file in remove:
            del extra[file]
    for row in checked:
        if row["file"] in extra:
            plan.append({k: row[k] for k in ("origin", "file", "size", "sha512")})
        elif row["status"] == "accepted":
            row["status"] = "rejected"
    can_build = bool(loader and rows) and not any(n["status"] == "invalid" for n in notices)
    totals = dict(target=len(paths), nested=sum(bool(x["depth"]) for x in active), edges=edges,
                  missing=sum(i["status"] == "missing" for i in issues),
                  conflicts=sum(i["status"] in ("breaks", "conflict") for i in issues),
                  review=sum(i["status"] in ("unknown", "ambiguous", "nested_review") for i in issues),
                  candidates=len(checked), accepted=len(extra), notices=len(notices))
    return {"schema": "mcbridge.instance/1", "game": GAME, "loader": loader, "java": 21,
            "totals": totals, "bytes": sum(x["size"] for x in plan), "canBuild": can_build,
            "files": plan, "notices": notices, "checked": checked, "blocked": blocked, "issues": issues,
            "limits": ["client_static_only", "nested_versions_not_resolved", "no_game_or_world_test"]}


def assemble(report, target, incoming, job, protected, progress):
    """Check input and output bytes before publishing a fresh draft."""
    loader = report["loader"]
    if not report["canBuild"] or not mods.numeric(loader):
        raise Refused("请提供有效的目标清单并复核目标文件")
    job = files.destination(job, protected)
    files.require_new(job)
    target = files.directory(target)
    expected = {r["file"] for r in report["files"] if r["origin"] == "target"}
    if expected != {p.name for p in inputs(target)}:
        raise Refused("目标文件列表已变化，请重新体检")
    if shutil.disk_usage(job.parent).free < report["bytes"] + (16 << 20):
        raise Refused("磁盘空间不足，请选择其他位置")
    job.mkdir()
    staged = job / ".building"
    mods_dir = staged / ".minecraft" / "mods"
    mods_dir.mkdir(parents=True)
    for i, row in enumerate(report["files"], 1):
        name = row["file"]
        if Path(name).name != name or not name.lower().endswith(".jar"):
            raise Refused("文件名异常")
        if i == 1 or i % 20 == 0:
            progress(f"复制并校验　{i} / {len(report['files'])}")
        root = target if row["origin"] == "target" else incoming
        dest = files.directory(mods_dir) / name
        with files.reader(files.directory(root) / name) as stream, files.new_file(job, dest) as output:
            if digest(stream, output) != row["sha512"]:
                raise Refused("待复制文件已变化，请重新分析")
        with files.reader(dest) as stream:
            if digest(stream) != row["sha512"]:
                raise Refused("副本摘要不符")
    metadata = {"formatVersion": 1, "components": [
        {"uid": "net.minecraft", "version": GAME, "important": True},
        {"uid": "net.fabricmc.fabric-loader", "version": loader}]}
    files.save(job, staged / "mmc-pack.json", metadata)
    with files.new_file(job, staged / "instance.cfg") as out:
        out.write(b"[General]\nInstanceType=OneSix\nname=MCBridge 1.21.1 - untested\n")
    files.save(job, job / "audit.json", report)
    with files.new_file(job, job / "audit.html") as out:
        out.write(render(report).encode("utf-8"))
    final = job / "instance"
    files.require_new(final)
    staged.rename(final)
    return {"path": str(final), "count": len(report["files"]), "digest": files.fingerprint(report)}


def render(report):
    def table(title, rows):
        if not rows:
            return ""
        body = []
        for row in rows:
            info = ""
            if "kind" in row:
                installed = ", ".join(row["actual"]) or "未确认"
                info = f'{row["mod"]} · {row["kind"]} {row["name"]} {row["rule"]}　/　发现 {installed}'
            elif "sha512" in row:
                info = "SHA-512 " + row["sha512"]
            body.append(f'<article><b>{escape(row["file"])}</b>　{LABELS[row["status"]]}'
                        f'<small>{escape(info)}</small></article>')
        return f'<h2>{title} · {len(rows)}</h2>' + "".join(body)

    t = report["totals"]
    ordered = sorted(report["issues"], key=lambda i: i["status"] in ("unknown", "ambiguous", "nested_review"))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>MCBridge · 依赖与候选文件</title>
<style>body{{max-width:960px;margin:30px auto;padding:0 5%;font:16px/1.65 system-ui;color:#153831}}
h1{{border-top:5px solid #006652;padding-top:12px}}h2{{font-size:19px;background:#e4f2eb;padding:10px}}
article{{padding:12px;border-bottom:1px solid #d2dedb;overflow-wrap:anywhere}}small{{display:block;color:#50675d}}</style>
<h1>依赖与候选文件 · 1.21.1</h1>
<p>客户端　·　Fabric Loader {report["loader"] or "未确认"}　·　按 Java 21 检查</p>
<p>目标 {t["target"]} 个顶层文件，计划加入 {t["accepted"]} 个候选。读取 {t["nested"]} 个内嵌组件，检查 {t["edges"]} 条声明。</p>
<p>未找到依赖 {t["missing"]} 条，版本或声明冲突 {t["conflicts"]} 条，待核对 {t["review"]} 条。</p>
<p>仅静态检查 depends 和 breaks。未求解内嵌组件最终版本，也未验证启动、玩法与存档。完整文件清单和摘要见 JSON。</p>
{table("本地候选", report["checked"])}{table("候选未加入的依赖证据", report["blocked"])}
{table("目标文件提示", report["notices"])}{table("拟生成实例的依赖提示", ordered)}</html>"""
