"""Read a closed old world against a local Fabric client mod directory. No game or network."""
from collections import Counter, defaultdict
from html import escape

from . import electric, files, furnace_line, instance, kiln, locations, mods, nested
from .audit import Audit
from .difference import GAPS
from .world import IDENTIFIER

STATUS = {"absent": "未找到同名 ID", "review": "版本或描述待查", "alias": "仅有替代标识",
          "nested": "仅有内嵌组件", "direct": "有同名声明"}
NOTES = {
    "absent": "核对原模组、改名和替代关系。在旧版副本中取出重要物品。",
    "review": "检查提供者重复、描述缺失和游戏版本要求。",
    "alias": "替代标识不保证能读取旧数据。请查作者的迁移说明。",
    "nested": "组件可能未被加载。请复核 Loader 实际选择的版本。",
    "direct": "仍需确认注册名和数据格式，并在副本中存盘重启。",
}


def providers(folder, progress, *, kiln_files=None):
    paths = instance.inputs(folder)
    budget = [instance.LIMIT, 2048]
    found = defaultdict(set)
    unreadable = skipped = 0
    for i, path in enumerate(paths, 1):
        if i == 1 or i % 20 == 0:
            progress(f"读取目标模组及内嵌组件　{i} / {len(paths)}")
        entry, parts, issue = instance.inspect_jar(path, budget)
        if issue == "server":
            skipped += 1
            continue
        if issue:
            unreadable += 1
        for part in parts:
            if kiln_files is not None and (part["id"] == "emis_kiln" or "emis_kiln" in part["aliases"]):
                external = part["id"] == "emis_kiln" and not part["depth"] and not issue
                kiln_files.append(entry["sha512"] if external else None)
            requirements = [value for kind, key, value in part["rules"]
                            if kind == "depends" and key == "minecraft"]
            match = any(mods.matches(rule, instance.GAME) == "match" for rule in requirements)
            status = ("review" if issue else "nested" if part["depth"] else
                      "direct" if match else "review")
            found[part["id"]].add((i, status))
            for alias in part["aliases"]:
                found[alias].add((i, "review" if issue else "alias"))
    if paths != instance.inputs(folder):
        raise files.Refused("目标目录有变化，请关闭同步程序后重新检查")
    labels = {}
    for namespace, hits in found.items():
        kinds = {kind for _, kind in hits}
        if "direct" in kinds:
            labels[namespace] = "direct" if len(hits) == 1 else "review"
        else:
            labels[namespace] = "review" if "review" in kinds else "alias" if "alias" in kinds else "nested"
    return labels, {"files": len(paths), "serverOnly": skipped, "unreadable": unreadable,
                    "declaredIdsAndAliases": len(labels)}


def scan(world, target, progress=lambda _: None, *, local=False):
    world, target = files.directory(world), files.directory(target)
    files.disjoint(world, target)
    progress("只读清点旧世界的容器、物品和方块实体")
    audit = Audit(world, set(), keep_positions=local is True)
    if audit.version != 3465:
        raise files.Refused("升级前预警仅支持 1.20.1 来源世界和 1.21.1 Fabric 目标")
    kiln_files = []
    declarations, info = providers(target, progress, kiln_files=kiln_files)
    counts = defaultdict(Counter)
    inner = {"read": 0, "stacks": 0, "unresolved": 0, "empty": 0}
    blind = invalid = 0

    def row(identifier):
        nonlocal invalid
        if not IDENTIFIER.fullmatch(identifier):
            invalid += 1
            return None
        namespace = identifier.partition(":")[0]
        return None if namespace == "minecraft" else counts[namespace]

    for key, (name, items) in audit.groups.items():
        if key[0] == "container":
            holder = row(name)
            if holder is not None:
                if items is None:
                    holder["opaque"] += 1
                else:
                    holder["containers"] += 1
                    holder["heldStacks"] += len(items)
        for item in items or ():
            for path, entry in nested.walk(item):
                store = entry.get("inner")
                if store and store["state"] == "read":
                    inner["read"] += 1
                    inner["empty"] += int(not store["items"])
                elif store:
                    inner["unresolved"] += 1
                    blind += 1
                if path:
                    inner["stacks"] += 1
                owner = row(entry["id"])
                if owner is not None:
                    owner["innerStacks" if path else "stacks"] += 1
                    owner["innerUnits" if path else "units"] += entry["count"]
    for identifier, number in audit.unknown.items():
        owner = row(identifier)
        if owner is not None:
            owner["opaque"] += number

    rows = []
    for namespace, values in counts.items():
        status = declarations.get(namespace, "absent")
        rows.append({"namespace": namespace, "status": status,
                     **{k: values[k] for k in ("containers", "heldStacks", "stacks", "units", "opaque",
                                                "innerStacks", "innerUnits")}})
    rows.sort(key=lambda r: (list(STATUS).index(r["status"]), r["namespace"]))
    totals = Counter(r["status"] for r in rows)
    gaps = audit.gaps()
    incomplete = bool(gaps or blind or invalid or not declarations or info["unreadable"])
    report = {"schema": "mcbridge.preflight/1", "sourceVersion": "1.20.1", "targetVersion": instance.GAME,
            "furnaces": electric.summary(audit), "furnaceLines": furnace_line.summary(audit.lines),
            "kilns": kiln.summary(audit.kilns, kiln_files, info["unreadable"]),
            "target": info, "gaps": gaps, "invalidIds": invalid, "blindStacks": blind, "inner": inner,
            "totals": {k: totals[k] for k in STATUS}, "rows": rows, "incomplete": incomplete,
            "worldRetention": None, "limits": ["namespace_heuristic", "direct_slots_and_block_entities",
            "no_plain_blocks_entities_or_private_storage", "no_runtime_or_recovery_verdict"]}
    if local is True:
        report["mode"] = "local"
        report["locations"] = locations.collect(audit, declarations)
    return report


def redact(report):
    return {k: report[k] for k in ("schema", "sourceVersion", "targetVersion", "target", "gaps", "invalidIds",
                                    "blindStacks", "inner", "totals", "rows", "incomplete", "worldRetention", "limits",
                                    "furnaces", "furnaceLines", "kilns")}


def line_html(counts):
    if not counts["observed"]:
        return ""
    return (f'<h2>电炉附近的漏斗</h2><aside>共 {counts["observed"]} 台电炉，'
            f'上漏斗有物品 {counts["upperLoaded"]} 台，下漏斗有物品 {counts["lowerLoaded"]} 台，'
            f'连接或物料未核实 {counts["unverified"]} 台。各项可能重叠。'
            '请先在旧版副本停止上料，核对漏斗朝向、进出料设置和收集木桶。炉内空槽不代表产线已清空。</aside>')


def kiln_html(counts):
    if not counts.get("observed"):
        return ""
    return (f'<h2>Emi’s Kiln 窑炉</h2><p>共 {counts["observed"]} 台，输入槽有沙 {counts["loaded"]} 台，'
            f'未核实 {counts["unverified"]} 台。</p><p>{escape(counts["advice"])}</p>')


def furnace_html(counts):
    if not any(counts.values()):
        return ""
    warning = ("请在旧版副本停止上料，等出料完成或取回原料，核对上下游库存后再升级。"
               if counts["stacked"] or counts["single"] else "")
    return (f'<h2>电炉升级前检查</h2><aside>输入槽堆叠 <strong>{counts["stacked"]}</strong> 台，'
            f'单件输入 {counts["single"]} 台，只有其他槽有物品 {counts["other"]} 台，'
            f'三槽未见物品 {counts["empty"]} 台，未核实 {counts["unknown"]} 台。{warning}'
            '请手动检查未核实的设备。同名模组仍可能读取异常，不能从槽位判断是否正在加工或会损失多少。'
            '本机处理清单可查看位置、物品和储能。</aside>')


def html(report):
    inner = report["inner"]
    private = report.get("mode") == "local"
    details = locations.render(report["locations"], STATUS) if private else ""
    privacy = ("本机明细 · 含位置、注册名和角色摘要，请勿公开" if private else
               "此报告列出命名空间，隐藏具体物品名、路径和坐标。")
    t, info = report["totals"], report["target"]
    title = ("暂停升级，先核对缺口" if t["absent"] else
             "暂停升级，先核对窑炉和目标文件" if report.get("kilns", {}).get("observed") else
             "暂停升级，先检查电炉输入槽" if report["furnaces"]["stacked"] else
             "暂停升级，先检查电炉附近的漏斗" if any(report["furnaceLines"][key]
                                                  for key in ("upperLoaded", "lowerLoaded", "unverified")) else
             "有未核实的记录，请先复查" if report["incomplete"] or any(t[k] for k in STATUS if k != "direct")
             else "当前范围未见同名缺口，仍需副本验证")
    rows = []
    for r in report["rows"]:
        kind = r["status"]
        rows.append(f'<tr><th>{escape(r["namespace"])}</th><td>{STATUS[kind]}</td>'
                    f'<td>{r["containers"]} 个 / {r["heldStacks"]} 堆</td>'
                    f'<td>{r["stacks"]} 堆 / {r["units"]} 件</td>'
                    f'<td>{r["innerStacks"]} 堆 / {r["innerUnits"]} 件</td><td>{r["opaque"]}</td>'
                    f'<td>{NOTES[kind]}</td></tr>')
    if not rows:
        rows.append('<tr><td colspan="7">已读记录中没有可列出的非原版命名空间。</td></tr>')
    gaps = "、".join(f"{GAPS[k][0]} {n}" for k, n in report["gaps"].items()) or "未记录其他扫描异常"
    warning = ("目标模组描述未读全或没有可识别的客户端声明。请先检查所选目录。"
               if info["unreadable"] or not info["declaredIdsAndAliases"] else "")
    ns_result = (f'未找到同名 ID 的命名空间 <strong>{t["absent"]}</strong> 个，另有 {t["alias"]+t["nested"]+t["review"]} 个需复查。'
                 if t["absent"] or t["alias"] or t["nested"] or t["review"]
                 else '在已读范围内未发现缺失同名 ID 的命名空间。')
    scope_note = ('<strong>检测覆盖范围限制：</strong>注册名前缀可能与模组 ID 不同；'
                  '仅核对已识别容器、直接槽位及部分背包/潜影盒内层，未覆盖普通方块、实体、任务、脚本和模组私有存储。'
                  '未发现缺口不代表无损，同名声明也不保证可启动或可用。')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>MCBridge · 升级前预警{" · 本机明细" if private else ""}</title><style>
body{{max-width:1110px;margin:auto;padding:26px 18px;color:#173a39;background:#f5f8f6;font:16px/1.7 system-ui,sans-serif}}
h1{{font-size:clamp(24px,4vw,34px);margin:12px 0}}header{{border-bottom:2px solid #1b5854;padding-bottom:10px}}
div{{overflow:auto}}table{{width:100%;border-collapse:collapse;background:white;font-size:15px}}
td,th{{padding:12px;text-align:left;border-bottom:1px solid #d6e0df;overflow-wrap:anywhere}}
th{{color:#164d48}}thead th{{background:#164d48;color:white}}td:nth-child(2),strong{{color:#8e361b}}
td:last-child{{width:29%}}aside{{padding:12px 16px;background:#fff2df;border-left:4px solid #a85121}}
article{{background:white;border:1px solid #d0ded9;padding:12px 18px;margin:14px 0;overflow-wrap:anywhere}}
article h3,article p{{margin:6px 0}}article small{{color:#91400e}}.stack{{border-top:1px solid #dae3de;padding-top:8px}}
.inside{{background:#edf5f1;padding:10px 16px 10px 32px;border-left:3px solid #317b68}}.inside li+li{{margin-top:8px}}
@media print{{.stack,h3{{break-inside:avoid}}}}
@media(max-width:740px){{table{{min-width:760px}}}}@media print{{div{{overflow:visible}}table{{min-width:0;font-size:11px}}td,th{{padding:5px}}}}
</style><header>MCBridge　/　升级前预警　·　1.20.1 → Fabric 1.21.1</header>
{"<p><strong>"+privacy+"</strong></p>" if private else ""}
<h1>{title}</h1><aside>{ns_result}{" " + warning if warning else ""}</aside>
<p>{scope_note}</p>
{kiln_html(report.get("kilns", {}))}
{furnace_html(report["furnaces"])}
{line_html(report["furnaceLines"])}
<p>目标目录共 {info["files"]} 个 JAR，跳过仅限服务端的文件 {info["serverOnly"]} 个，描述未读全 {info["unreadable"]} 个。
仅核对所选目录。替换文件或生成新草稿后，请重新扫描。</p>
<p>读取内层主仓 <b>{inner["read"]}</b> 个，共 <b>{inner["stacks"]}</b> 堆物品（含原版），其中无物品记录的主仓 {inner["empty"]} 个。
另有 {inner["unresolved"]} 个内部存储未核实。下表只列非原版命名空间。</p>
<div><table><thead><tr><th>命名空间</th><th>目标声明</th><th>容器 / 内含物品</th><th>直接物品</th><th>内层物品</th>
<th>未解码方块实体</th><th>建议</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p>容器按容器的注册名前缀统计，内含堆数包括原版物品。物品按自己的注册名前缀统计，含直接槽位、随身和末影库存。
同一堆可能出现在两列，不能相加。未解码方块实体不代表空容器。</p>
{details}
<h2>还需查什么</h2><p>格式不明的标识 {report["invalidIds"]} 条。{gaps}。</p>
<p>仅尝试读取标准旅行背包的 27 格主仓和原版潜影盒，最多三层。未检查工具栏、升级件、普通方块、实体和其他模组私有存储。{privacy}
没有运行游戏或读取目标存档。请保留原件，在独立副本中验证存盘、重启和实际取用。</p></html>"""
