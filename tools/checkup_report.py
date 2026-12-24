"""Render the same findings as UTF-8 text, JSON and a standalone, script-free page."""
import html
import json
from pathlib import Path

LABEL = {
    "stop": "暂停迁移", "unknown": "待核实", "partial": "仅部分核对",
    "changed": "发现差异", "matched": "受检字段相符", "pending": "待完工",
    "conflict": "多个候选", "blocked": "已阻止", "global": "全局候选", "local": "独立候选",
    "cleanStatic": "静态正常", "blockedStatic": "静态阻断", "wrongLoader": "加载器不匹配",
    "needsDependency": "缺依赖", "needsNamespaceIndex": "缺命名空间索引",
}
ACTION = {"replace": "换官方新版", "migrate": "需要处理", "try": "可以先试", "unchecked": "未查询",
          "check": "没有官方新版"}
ORDER = {"migrate": 0, "check": 0, "try": 1, "unchecked": 2, "replace": 3}


def upgrade_line(i, row, prefix=""):
    line = f"{i:02d}　{prefix}{safe(row['file'])} → {ACTION[row['action']]}"
    if row.get("currentSupportsTarget"):
        line = line.replace(f" → {ACTION['replace']}", " → 当前版本已标明支持目标版本")
    elif row.get("officialVersion"):
        line += f" {safe(row['officialVersion'])}"
    elif row.get("modrinth") == "unlisted":
        line += "（Modrinth 未收录）"
    if row.get("inPack") is False:
        line += " · 整合包新版已去掉"
    return line


def pack_block(pack):
    yield "heading", ["整合包作者的做法"]
    yield "info", [f"{safe(pack['slug'])} {safe(pack['version'])} · 去掉 {pack['dropped']} 个 · 新增 {len(pack['added'])} 个",
                   "作者去掉的模组可能已不需要，或已换成新增的模组。工具不判断谁替代谁。",
                   *(f"新增 · {safe(t)}" for t in pack["added"])]
DIR = {"directory": "存在", "blocked": "链接或不可读", "absent": "未发现", "file": "非目录"}


def safe(value):
    """Keep externally supplied names on a single terminal line."""
    return "".join(c if c.isprintable() else "?" for c in str(value))


def findings(record):
    """Each row contains a status and the exact lines both outputs will display."""
    demo = record["mode"] == "demo"
    state = record["conclusion"]
    yield state, [LABEL[state] + (" · 历史样例回放" if demo else " · 只读检查"),
                  "各项输入独立核对。未打开世界、执行模组或确认整包兼容。"]
    if "instances" in record:
        yield "heading", ["实例目录"]
        directory = record["directoryStatus"]
        yield directory, [f"{LABEL[directory]} · 未自动选定任何目录",
                          "路径相对于输入根目录。仅检查目录与版本标记，未读取启动器配置。"]
        for entry in record["instances"]:
            lines = [f"{safe(c['directory'])} · mods {DIR[c['mods']]}，saves {DIR[c['saves']]}"
                     for c in entry["candidates"]]
            yield entry["status"], [f"{LABEL[entry['status']]} · {safe(entry['name'])}", *lines]
    if "checks" in record:
        checks = record["checks"]
        yield "heading", ["存档读数对照"]
        yield "info", ["　".join(f"{LABEL[k]} {sum(c['status'] == k for c in checks)}"
                               for k in ("changed", "matched", "pending", "unknown")),
                       "只比较给定读数。旧格式区块仍待验证，不计作丢失。"]
        for c in checks:
            key = c["status"]
            pos = ", ".join(map(str, c["position"])) if c["position"] else "未知"
            coverage = c["coverage"]
            scope = (f"目标端 {coverage['full']} 个完整区块中 {coverage['oldFull']} 个仍为旧格式"
                     if coverage else "区块覆盖范围待核实")
            yield key, [f"{LABEL[key]} · {safe(c['title'])}",
                        *map(safe, c["detail"].splitlines()),
                        f"{safe(c['id'])} · 坐标 ({pos}) · {scope}"]
    if "static" in record:
        plan = record["static"]
        s, target = plan["summary"], plan["target"]
        yield "heading", ["模组静态分析"]
        yield "info", [f"{safe(target.get('loader', '加载器未知'))} · {safe(target.get('minecraft', '版本未知'))} · 共 {s['artifacts']} 项",
                       "　".join(f"{LABEL[k]} {s[k]}" for k in ("cleanStatic", "blockedStatic", "wrongLoader")),
                       "　".join(f"{LABEL[k]} {s[k]}" for k in ("needsDependency", "needsNamespaceIndex", "unknown"))]
        size = plan["reportedArtifacts"]
        if size is None:
            yield "unknown", ["原报告未注明记录总数，完整性待核实。"]
        elif size != s["artifacts"]:
            message = "缺少记录" if size > s["artifacts"] else "记录数不一致"
            yield "unknown", [f"{message} · 原报告 {size} 项，实际 {s['artifacts']} 项。"]
        prior = plan["reportedCleanStatic"]
        if prior is not None and prior != s["cleanStatic"]:
            yield "changed", [f"原报告静态正常 {prior}，逐项复算为 {s['cleanStatic']}。原始文件未更改。"]
        upgrades = plan.get("upgrades")
        if upgrades:
            u = upgrades["summary"]
            yield "heading", ["官方新版"]
            yield "info", ["　".join(f"{ACTION[k]} {u[k]}" for k in ("replace", "migrate", "try", "unchecked")),
                           f"来自 Modrinth · 查询于 {safe(upgrades['fetchedAt'] or '时间未知')}。"
                           "有官方新版的模组直接换新版，不必迁移。"]
            rows = sorted(enumerate(plan["rows"], 1), key=lambda r: ORDER[r[1]["action"]])
        else:
            rows = enumerate(plan["rows"], 1)
        for i, row in rows:
            k = row["category"]
            if "action" in row:
                yield k, [upgrade_line(i, row, f"{LABEL[k]} · ")]
            else:
                yield k, [f"{i:02d}　{LABEL[k]} · {safe(row['file'])}"]
        pack = upgrades.get("pack") if upgrades else None
        if pack:
            yield from pack_block(pack)
    if "upgradesOnly" in record:
        only = record["upgradesOnly"]
        s, target = only["summary"], only["target"]
        yield "heading", ["官方新版"]
        yield "info", [f"{safe(target.get('loader', '加载器未知'))} · {safe(target.get('minecraft', '版本未知'))} · 共 {s['artifacts']} 项",
                       f"{ACTION['replace']} {s['replace']}　{ACTION['check']} {s['check']}",
                       f"来自 Modrinth · 查询于 {safe(only['fetchedAt'] or '时间未知')}。未做静态分析，"
                       "没有官方新版的模组需要自己查替代或决定不要。"]
        ordered = sorted(enumerate(only["rows"], 1), key=lambda r: ORDER[r[1]["action"]])
        for i, row in ordered:
            yield ("blockedStatic" if row["action"] == "check" else "cleanStatic"), [upgrade_line(i, row)]
        if only.get("pack"):
            yield from pack_block(only["pack"])
    yield "heading", ["证据范围"]
    yield "info", [f"记录格式 {record['schema']} · SHA-256",
                   *(f"{k} · {v}" for k, v in record["sources"].items())]
    if demo:
        yield "info", ["静态计划来自 p0，存档读数来自 V07 自建样例的主世界区块 (0, 0)。",
                       "这些独立样例不属于同一个整合包，也不代表当前电脑上的存档。"]


def as_json(record):
    return json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)


def render(record, output):
    if output == "json":
        return as_json(record)
    if output == "text":
        return "\n".join(("\n" if kind == "heading" else "") + "\n".join(lines)
                         for kind, lines in findings(record))
    css = Path(__file__).with_name("checkup.css").read_text("utf-8")
    blocks = []
    for i, (key, lines) in enumerate(findings(record)):
        tag = "h1" if i == 0 else "h2" if key == "heading" else "article"
        content = "".join(f'<span class="line">{html.escape(line)}</span>' for line in lines)
        blocks.append(f'<{tag} class="{key}">{content}</{tag}>')
    raw = as_json(record)
    # Escape the raw-text element even for adversarial names containing a closing script tag.
    payload = raw.replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MCBridge · {LABEL[record['conclusion']]} · 只读体检</title>
<style>{css}</style></head>
<body><header><strong>MCBridge</strong><span>本地体检　 /　 离线报告</span></header>
<main>{''.join(blocks)}
<details><summary>查看完整记录与文件指纹</summary><pre>{html.escape(raw)}</pre></details>
</main><script id="record" type="application/json">{payload}</script></body></html>"""
