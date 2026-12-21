"""Optional, user-initiated lookup of public Modrinth metadata for local gaps."""
from collections import Counter
from datetime import datetime, timezone
from html import escape
from http.client import HTTPSConnection, HTTPException
import json
import re
import time
from urllib.parse import urlencode

ID = re.compile("[A-Za-z0-9]{8}")
FILTER = urlencode({"loaders": '["fabric"]', "game_versions": '["1.21.1"]'})
MAX_BYTES = 4 << 20
KINDS = {"release": 3, "beta": 2, "alpha": 1}
LABELS = {"release": "正式版 · 不同文件", "same": "正式版 · 文件相同", "preview": "仅测试版",
          "empty": "未查到匹配", "unverified": "来源未确认",
          "invalid": "响应异常", "failed": "查询失败", "rate_limit": "请求受限", "skipped": "尚未查询"}
RETRY = {"failed", "invalid", "rate_limit", "skipped"}


def gaps(scan):
    """Project IDs must be derived from the local, hash-checked source index."""
    files = {f["file"]: f for f in scan["source"]["files"]}
    rows = []
    for item in scan["plan"]:
        if item["status"] != "gap":
            continue
        src = files[item["source"]]
        project = src.get("project")
        if src["pack"] != "verified" or not ID.fullmatch(project or ""):
            project = None
        rows.append({"source": src["file"], "mod": src["id"], "project": project,
                     "sourceHash": src["sha512"], "reason": item["reason"]})
    return rows


def fetch(project):
    if not ID.fullmatch(project):
        raise ValueError("Invalid project")
    # Fixed origin, no redirects, cookies, authentication or mod downloads.
    conn = HTTPSConnection("api.modrinth.com", timeout=8)
    try:
        conn.request("GET", "/v2/project/" + project + "/version?" + FILTER, headers={
            "User-Agent": "SelYio666/mcbridge1201/0.3 (https://github.com/SelYio666/mcbridge1201)",
            "Accept": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            return res.status, None
        body = res.read(MAX_BYTES + 1)
        return 200, json.loads(body) if len(body) <= MAX_BYTES else None
    finally:
        conn.close()


def strings(values):
    return isinstance(values, list) and all(isinstance(s, str) for s in values)


def choose(project, status, versions):
    if status != 200:
        return {"status": "rate_limit" if status == 429 else "failed"}
    if not isinstance(versions, list):
        return {"status": "invalid"}
    options = []
    for v in versions:
        if (not isinstance(v, dict) or v.get("project_id") != project
                or not strings(v.get("loaders")) or not strings(v.get("game_versions"))
                or not isinstance(v.get("status"), str)):
            return {"status": "invalid"}
        if (v["status"] != "listed" or "fabric" not in v["loaders"]
                or "1.21.1" not in v["game_versions"]):
            continue
        try:
            kind = v["version_type"]
            published = datetime.fromisoformat(v["date_published"].replace("Z", "+00:00"))
            files = v["files"]
            primary = [f for f in files if f["primary"] is True]
            if (not isinstance(files, list) or len(primary) != 1 or not ID.fullmatch(v["id"])
                    or not isinstance(v["version_number"], str) or not v["version_number"].strip()
                    or published.tzinfo is None):
                return {"status": "invalid"}
            f = primary[0]
            digest = f["hashes"]["sha512"]
            if (not f["filename"].lower().endswith(".jar") or not re.fullmatch("[0-9a-f]{128}", digest)
                    or type(f["size"]) is not int or f["size"] <= 0
                    or not f["url"].startswith("https://cdn.modrinth.com/")):
                return {"status": "invalid"}
            options.append(((KINDS[kind], published, v["id"]), {
                "version": v["version_number"], "id": v["id"], "type": kind,
                "published": v["date_published"], "file": f["filename"], "sha512": digest,
                "size": f["size"], "download": f["url"],
                "url": "https://modrinth.com/mod/" + project + "/version/" + v["id"]}))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return {"status": "invalid"}
    if not options:
        return {"status": "empty"}
    best = max(options, key=lambda x: x[0])[1]
    return {"status": "release" if best["type"] == "release" else "preview",
            "candidate": best, "options": len(options)}


def query(rows, progress, cancel, previous=None):
    # Retry only incomplete projects in the current report. Do not re-send good rows.
    cached = {}
    if previous:
        for r in previous["rows"]:
            if r["project"] and r["status"] not in RETRY:
                cached[r["project"]] = {k: r[k] for k in ("status", "candidate", "options") if k in r}
                if r["status"] == "same":
                    cached[r["project"]]["status"] = "release"
    todo = list(dict.fromkeys(r["project"] for r in rows if r["project"] and r["project"] not in cached))
    misses = 0
    stop = None
    start = time.monotonic()
    for i, project in enumerate(todo, 1):
        if cancel.wait(.25 if i > 1 else 0):
            stop = "cancelled"
            break
        if time.monotonic() - start > 150:
            stop = "timeout"
            break
        progress(f"正在查询 Modrinth　{i} / {len(todo)}")
        try:
            result = choose(project, *fetch(project))
        except (OSError, HTTPException):
            result = {"status": "failed"}
        except (ValueError, RecursionError):
            result = {"status": "invalid"}
        cached[project] = result
        misses = misses + 1 if result["status"] in RETRY else 0
        if result["status"] == "rate_limit" or misses >= 3:
            stop = "rate_limit" if result["status"] == "rate_limit" else "unavailable"
            break
    output = []
    for r in rows:
        p = r["project"]
        row = {**r, **cached.get(p, {"status": "skipped" if p else "unverified"})}
        if "candidate" in row:
            row["identical"] = row["candidate"]["sha512"] == row["sourceHash"]
            if row["identical"] and row["status"] == "release":
                row["status"] = "same"
        output.append(row)
    counts = Counter(r["status"] for r in output)
    return {"schema": "mcbridge.releases/1", "target": "Fabric 1.21.1",
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stop": stop,
            "totals": dict(counts), "incomplete": sum(counts[x] for x in RETRY), "rows": output,
            "limits": ["metadata_only", "no_dependencies", "no_runtime_test", "not_install_advice"]}


def render(report):
    blocks = []
    for key, label in LABELS.items():
        count = report["totals"].get(key, 0)
        if not count:
            continue
        blocks.append(f"<section><h2>{label} · {count}</h2>")
        for row in report["rows"]:
            if row["status"] != key:
                continue
            detail = "请提供可信的旧版清单，核对文件和项目来源。"
            if key in RETRY:
                detail = "此项尚无可靠结果。请稍后重试。"
            elif key == "empty":
                detail = "未发现该项目公开列出的 Fabric 1.21.1 文件。"
            elif "candidate" in row:
                v = row["candidate"]
                detail = (f'<a rel="noreferrer noopener" target="_blank" href="{escape(v["url"])}">'
                          f'{escape(v["version"])} ↗</a> · {v["type"]} · {escape(v["published"][:10])}'
                          f'<small>{escape(v["file"])}</small>')
                if row["identical"]:
                    detail += "<small>与旧文件的 SHA-512 一致。</small>"
            note = "目标已有文件的版本声明不符。" if row["reason"] == "version_mismatch" else ""
            blocks.append(f'<article><div><b>{escape(row["mod"])}</b><small>{escape(row["source"])}</small>'
                          f'<small>{note}</small></div><div>{detail}</div></article>')
        blocks.append("</section>")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<meta name="referrer" content="no-referrer"><title>MCBridge · 缺口查询</title>
<style>body{{margin:34px auto;max-width:1000px;padding:0 5%;font:16px/1.6 system-ui,sans-serif;color:#183830}}
h1{{border-top:5px solid #007962;padding-top:18px}}h2{{font-size:19px;background:#e4f2eb;padding:10px 14px}}
article{{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:12px;border-bottom:1px solid #d2dedb;
overflow-wrap:anywhere;break-inside:avoid}}small{{display:block;color:#526963}}a{{color:#006451}}
@media(max-width:640px){{article{{grid-template-columns:1fr;gap:6px}}}}</style>
<h1>模组缺口查询 · Fabric 1.21.1</h1>
<p>Modrinth　·　{report["updated"]}　·　共 {len(report["rows"])} 项　·　查询未完成 {report["incomplete"]} 项</p>
<p>按旧文件计数，仅查同项目。优先正式版，其次 Beta、Alpha，各选同类最新文件。点击版本号打开发布页。</p>
<p>整合包可能主动移除了这些模组。没有下载模组或验证依赖、运行与存档兼容性。报告含文件名。</p>
{''.join(blocks)}</html>"""
