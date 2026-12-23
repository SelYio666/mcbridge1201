"""Standalone escaped, printable HTML. No requests, no embedded input files."""
from html import escape
import json

from . import furnace_line, kiln
from .nested import MESSAGES
from .loot import LABELS as LOOT_LABELS

STATUS = {"placeholder": "占位", "changed": "有差异", "unverified": "未核实",
          "added": "目标新增", "aligned": "已查字段相符"}
GROUP = {"container": "容器", "Inventory": "随身库存", "EnderItems": "末影库存",
         "sourceStacks": "源侧物品堆"}
LABELS = {
    "target_air": "目标原位置已读到空气",
    "name": "名称", "damage": "损耗", "enchants": "附魔", "stored": "书本附魔",
    "custom": "自定义字段", "count": "数量", "id": "物品标识", "new_here": "此槽新增",
    "not_here": "原槽未见", "chunk_not_read": "未读到对应区块", "old_chunk": "区块仍是其他版本",
    "old_player": "角色数据仍是其他版本", "placeholder": "命中指定占位标识",
    "possible_placeholder": "疑似占位，需实测", "unreadable_or_conflict": "记录冲突或无法识别",
    "container_changed": "容器类型不同", "block_state_conflict": "方块状态与容器记录不一致",
    "group_not_found": "目标未找到同一库存", "source_not_found": "来源未找到同一库存",
    "storage_network": "存储网络未展开", "nested_storage": "内层需单独核对",
    "malformed_fields": "属性格式不明", "mixed_format": "新旧字段混用",
    "extra_enchantment_data": "附魔含未解析字段",
}
GAPS = {
    "storage_network": ("存储网络记录", "在副本打开终端，核对网络总量与实际取出结果。"),
    "other_block_entities": ("未解析的方块实体", "单独复核模组机器、存储和其他专有数据。"),
    "unobserved_dimensions": ("未观测维度", "确认维度是否曾生成，核对其区域目录。"),
    "region_issues": ("异常区域文件", "从备份复核文件与区块表，勿覆盖原件。"),
    "chunk_issues": ("损坏或未读区块", "核对对应区域文件，缺读处不计为零。"),
    "old_chunks": ("版本与世界不一致的区块", "在隔离副本加载指定位置、保存重启后复查。"),
    "player_issues": ("玩家异常记录", "分别复核内嵌玩家和离线文件，不合并冲突数据。"),
    "container_issues": ("未读出物品列表的容器或方块实体", "含战利品表记录，请核对跳过原因。"),
    "unknown_mod_containers": ("未解码模组容器", "使用匹配的旧模组副本查验。"),
}


def h(value):
    return escape(str(value))


def stack(value):
    if value is None:
        return "未读取或此槽未见"
    fields = value.get("fields", {})
    parts = [f"{value.get('id', '物品')} × {value['count']}"]
    if "named" in fields:
        parts.extend(["有名称" if fields["named"] else "无名称", f"损耗 {fields['damage']}",
                      f"附魔 {fields['enchantCount']} 项", f"书本附魔 {fields['storedCount']} 项",
                      f"自定义 {fields['customCount']} 项"])
    elif fields:
        parts.extend([f"名称 {fields['name'] if fields['name'] is not None else '未设置'}",
                      f"损耗 {fields['damage']}"])
        for k in ("enchants", "stored", "custom"):
            pairs = json.dumps(fields[k], ensure_ascii=False, sort_keys=True)
            parts.append(f"{LABELS[k]} {pairs}")
    else:
        parts.append("属性无法解码")
    return " · ".join(parts)


def inner_html(delta):
    if not delta:
        return ""
    title = {"unknown": "主仓未核实", "changed": "主仓有差异", "aligned": "主仓已查字段相符"}[delta["state"]]
    notes = [f"{label} · {MESSAGES[delta[key]]}" for key, label in (("source", "来源"), ("target", "目标"))
             if delta[key] != "read"]
    lines = []
    for item in delta["rows"]:
        fields = "、".join(LABELS.get(key, key) for key in item["changes"])
        lines.append(f'<li>内槽 {item["slot"]} · {STATUS[item["status"]]}　{h(fields)}'
                     f'<br>来源　{h(stack(item["before"]))}<br>目标　{h(stack(item["after"]))}'
                     f'{inner_html(item.get("inner"))}</li>')
    if not lines and delta["state"] == "aligned":
        notes.append("两份已读主仓均无物品记录。")
    return f'<section><b>{title}</b><p>{h(" ".join(notes))}</p><ul>{"".join(lines)}</ul></section>'


def backpack_html(record):
    def show(side, item):
        if side == "current" and record["state"] == "legacy_only":
            return "未见新版字段"
        if record[side] is None:
            return "无法解码"
        if item is None:
            return "此格无记录"
        return f'{item.get("id", "物品")} × {item["count"]}'

    old, new = record["legacy"], record["current"]
    path = " → ".join(map(str, record["path"]))
    notes = ["旧字段无法解码" if old is None else f"旧字段 {old} 堆"]
    if record["state"] == "legacy_only":
        notes.append("未见新版字段")
    elif new is None:
        notes.append("新版字段无法解码")
    elif not new:
        notes.append("新版主仓记录为空")
    else:
        notes.append(f"新版字段 {new} 堆")
    if old and new and record["overlap"] == 0:
        notes.append("槽位不重叠，仍不可合并")
    lines = []
    for row in record["rows"]:
        label = f'内槽 {row["slot"]}'
        if row["changes"]:
            label += " · 同格不同 · " + "、".join(LABELS[k] for k in row["changes"])
        elif row["legacy"] and row["current"]:
            label += " · 仅标识和数量相同"
        cells = "".join(f'<div><small>{caption}</small>{h(show(side, row[side]))}</div>'
                        for side, caption in (("legacy", "旧字段"), ("current", "新版字段")))
        lines.append(f'<b>{h(label)}</b><div class="pair">{cells}</div>')
    return (f'<section><b>目标背包 · 槽 {h(path)}</b><p>{h(" · ".join(notes))}</p>'
            f'{"".join(lines)}</section>')


def slot_link(endpoint):
    path = endpoint["path"]
    anchor = f'{endpoint["ref"]}-s{path[0]}'
    label = f'{endpoint["ref"]} · {GROUP[endpoint["group"]]} · 槽 {" → ".join(map(str, path))}'
    return f'<a href="#{h(anchor)}">{h(label)}</a>'


def balance_html(balance):
    if not balance:
        return ""
    if balance["state"] == "unknown_seed":
        return "<p>无法核对世界种子，未计算物品总量。</p>"
    notice = (f'另跳过 {balance["excludedGroups"]} 组库存和 {balance["excludedSlots"]} 处槽位。'
              '缺读范围见页末。减少可能来自转存、消耗或未覆盖的库存，不能据此判定丢失。')
    if balance["state"] == "no_data":
        return f'<section><b>没有可比物品记录，无法判断总量变化。</b><p>{notice}</p></section>'
    labels = {"decreased": "减少", "attributes": "数量相同，属性分布不同", "increased": "增加",
              "repacked": "数量相同，分堆变化", "steady": "总量与分布相同"}
    lines, steady = [], []
    for row in sorted(balance["rows"], key=lambda r: list(labels).index(r["status"])):
        title = labels[row["status"]]
        if row["delta"]:
            title += f' {abs(row["delta"])}'
        label = row.get("id", row["label"])
        links = "　".join(f'{slot_link(s)}（{s["before"]} → {s["after"]}）' for s in row["samples"])
        evidence = (f'<details><summary>变化槽位 {row["changedSlots"]} 处，列出前 {len(row["samples"])} 处</summary>'
                    f'{links}</details>' if links else "")
        dest = steady if row["status"] == "steady" else lines
        dest.append(f'<li><b>{h(label)} · {title}</b>　{row["before"]} → {row["after"]} 件'
                    f'（{row["beforeStacks"]} → {row["afterStacks"]} 堆）{evidence}</li>')
    same = (f'<details><summary>总量与分布相同的 {len(steady)} 种物品，位置仍可能变化</summary>'
            f'<ul>{"".join(steady)}</ul></details>' if steady else "")
    return (f'<section class="balance"><b>可比库存总量 · {len(balance["rows"])} 种物品</b>'
            f'<p>按注册名分别汇总，只计可比槽位和已读主仓。{notice}</p>'
            f'<ul>{"".join(lines)}</ul>{same}</section>')


def moves_html(moves):
    if not moves:
        return ""
    lines = []
    for move in moves:
        label = f'{move.get("id", "物品")} × {move["count"]}'
        lines.append(f'<li><b>{h(label)}</b><div class="pair">'
                     f'<div><small>来源</small>{slot_link(move["source"])}</div>'
                     f'<div><small>可能去向</small>{slot_link(move["target"])}</div></div></li>')
    return (f'<section class="moves"><b>可能移位 · {len(moves)} 堆</b>'
            '<p>在可比范围内，两端各找到一堆标识和已查属性一致、数量相同的物品。'
            '点击槽位查看原始差异。仍需在副本核实，不能据此认定物品已保留。</p>'
            f'<ol>{"".join(lines)}</ol></section>')


def loot_html(report):
    info = report.get("lootTables")
    if not info or not info["groups"]:
        return ""
    counts = info["counts"]
    lines = "".join(f'<li>{label} · {counts[key]} 组</li>'
                    for key, label in LOOT_LABELS.items() if counts.get(key))
    skipped = report["quantityBalance"]["excludedGroups"]
    refs = "".join(f'<li>{h(item["container"])} · {h(item["table"])}'
                   f'　来源 {item["source"]} 处，目标 {item["target"]} 处</li>'
                   for item in info.get("references", ()))
    details = f'<b>本机引用明细</b><ul>{refs}</ul>' if refs else ""
    return (f'<section><b>战利品表容器（未开箱生成规则）· {info["groups"]} 组</b>'
            f'<small>属于已跳过的 {skipped} 组库存之一，与实际库存风险分开展示。</small>'
            f'<ul>{lines}</ul>{details}<p>战利品表记录生成规则，不能据此确定箱内物品；表名和种子字段一致也不保证实际产出相同。'
            '仅单侧观察到的记录不代表新增或丢失；只有来源已有物品而目标仅剩战利品表时，才会在顶部触发暂停升级。</p></section>')


def loot_side(side, fallback):
    if side["kind"] == "invalid":
        return "战利品字段异常或混有物品列表"
    if side["kind"] != "table":
        return fallback
    name = " · " + side["table"] if "table" in side else ""
    return "战利品表" + name + (" · 有种子字段" if side["seedPresent"] else " · 无种子字段")


def line_html(rows):
    entries = []
    for row in rows:
        line = row.get("line")
        if not line:
            continue
        delta = line["delta"]
        result = "不计算差值" if delta is None else f"折算变化 {delta:+d} 件"
        entries.append(f'<li><b>{h(row["ref"])} · {h(result)}</b><br>'
                       f'来源　{h(furnace_line.describe(line["before"]))}<br>'
                       f'目标　{h(furnace_line.describe(line["after"]))}</li>')
    if not entries:
        return ""
    return ('<section><h2>电炉产线核对</h2><p>上漏斗 / 炉内输入 / 炉内输出 / 下漏斗 / 木桶'
            '（件，? 表示未读出）</p><ul>' + "".join(entries) +
            '</ul><p>仅对符合已测竖直布局和物料的两端，按一件原料对应一件成品试算。'
            '取放、分流和配方变化都可能影响结果。差值不能证明损失，布局匹配也不能证明机器能运行。</p></section>')


def kiln_html(report):
    rows = report.get("kilns", {}).get("rows", [])
    if not rows:
        return ""
    entries = []
    for row in rows:
        where = f' · {row["dimension"]} {row["position"]}' if "position" in row else ""
        result = "未核实" if row["delta"] is None else f'沙与玻璃合计变化 {row["delta"]:+d}'
        entries.append(f'<li>{h(row["ref"])}{h(where)} · {h(result)}<br>'
                       f'来源　{h(kiln.describe(row["before"]))}<br>目标　{h(kiln.describe(row["after"]))}</li>')
    return ('<section class="balance"><h2>Emi’s Kiln 窑炉</h2><ul>' + "".join(entries) +
            '</ul><p>假设一份沙烧成一块玻璃，仅合计炉内沙和玻璃。煤单列。出入料也会改变合计，'
            '减少不能证明丢失，持平也不能证明恢复。请与首次升级前的备份核对。</p></section>')


def furnace_html(report):
    rows = report.get("electricFurnaces", {}).get("rows", [])
    if not rows:
        return ""
    slots = {}
    for item in report["rows"]:
        slots.setdefault(item["ref"], item["slot"])
    entries = []
    for row in rows:
        ref = row["ref"]
        where = f' · {row["dimension"]} {row["position"]}' if "position" in row else ""
        values = " → ".join(str(row[k]) if row[k] is not None else "未读出" for k in ("before", "after"))
        result = "未核实" if row["delta"] is None else f'变化 {row["delta"]:+d}' if row["delta"] else "储能相同"
        entries.append(f'<li><a href="#{h(ref)}-s{h(slots[ref])}">{h(ref)} 库存</a>'
                       f'{h(where)} · {h(values)} · {h(result)}</li>')
    return ('<section class="balance"><h2>电炉储能</h2><ul>' + "".join(entries) +
            '</ul><p>库存按槽位另查。加工、供电和物流都可能改变读数，不能据此断定丢失。'
            '建议在副本中先停机、取出成品，再核对升级和重启后的库存与储能。</p></section>'
            + line_html(rows))


def row_html(row):
    status = row["status"]
    label = f"{row['ref']} · {GROUP[row['group']]}"
    if row["slot"] is not None:
        label += f" · 槽 {row['slot']}"
    changes = [LABELS.get(key, key) for key in row["changes"] + row["flags"]]
    if row.get("innerRisk"):
        outcome = "目标主仓未读出" if row["innerRisk"] == "unread" else "目标主仓为空"
        changes.insert(0, f'来源主仓有 {row["sourceInnerStacks"]} 堆物品，{outcome}')
    if row["slot"] is None:
        left, right = [f"读到 {v} 堆" if v is not None else "未核实" for v in row["observedStackCounts"]]
        if "loot" in row:
            loot = row["loot"]
            left, right = loot_side(loot["source"], left), loot_side(loot["target"], right)
            changes = [LOOT_LABELS[loot["status"]]]
            changes.extend({"table": "表名变化", "seed": "种子字段变化"}[k] for k in loot["changes"])
            changes.extend(LABELS.get(k, k) for k in row["flags"]
                           if k != "unreadable_or_conflict" or loot["status"] == "unverified")
    else:
        left, right = stack(row["before"]), stack(row["after"])
    local = ""
    if "location" in row:
        local = '<details><summary>本地定位与证据</summary><pre>' + h(
            json.dumps(row, ensure_ascii=False, indent=2)) + '</pre></details>'
    anchor = f'{row["ref"]}-s{row["slot"]}'
    return (f'<article data-status="{status}" id="{h(anchor)}"><div class="head"><b>{h(label)}</b>'
            f'<strong>{STATUS[status]}</strong></div><h3>{h("、".join(changes) or "未发现所查字段差异")}</h3>'
            f'<div class="pair"><div><small>来源</small>{h(left)}</div>'
            f'<div><small>目标</small>{h(right)}</div></div>{inner_html(row.get("inner"))}'
            + "".join(map(backpack_html, row.get("backpackRecords", ())))
            + f'<p>{h(row["action"])}</p>{local}</article>')


def observations(record, caption, local):
    dims = []
    for dim in record["dimensions"]:
        if dim["read"] is not None:
            value = f'{dim["read"]} / {dim["allocated"]} 区块'
        elif dim["observedRead"] is not None:
            value = f'已读 {dim["observedRead"]}，总数未知'
        else:
            value = "未观测"
        dims.append(f'<li>{h(dim["label"])} · {h(value)} · 区域文件 {dim["regionFiles"]}</li>')
    gaps = []
    for key, count in record["gaps"].items():
        title, action = GAPS[key]
        gaps.append(f"<li><b>{title} {count}</b>　{action}</li>")
    more = ""
    if local:
        more = ("<details><summary>本地扫描明细</summary><pre>"
                + h(json.dumps(record, ensure_ascii=False, indent=2)) + "</pre></details>")
    version = {3465: "1.20.1", 3955: "1.21.1"}[record["dataVersion"]]
    return (f"<section><h3>{caption} · {version}</h3><ul>{''.join(dims)}</ul>"
            f"<ul class='gaps'>{''.join(gaps)}</ul>{more}</section>")


def risk_links(rows):
    links = []
    for r in rows:
        if len(links) == 6:
            break
        slot = r["slot"]
        label = f'{r["ref"]} · {GROUP[r["group"]]}'
        if slot is not None:
            label += f" · 槽 {slot}"
        links.append(f'<a href="#{h(r["ref"])}-s{h(slot)}">{h(label)}</a>')
    return "　".join(links)


def html(report):
    local = report["mode"] == "local"
    mode = "本地明细 · 含位置与名称，请勿公开" if local else "脱敏版 · 隐藏位置、角色标识和名称原文"
    total = len(report["rows"])
    inside = report.get("inner", {})
    summary = (f'<section><b>内层主仓</b>　有差异 {inside["changed"]}　未核实 {inside["unknown"]}　'
               f'已查字段相符 {inside["aligned"]}<p>按外层槽位统计。外层仍可能未核实，须另查实际取用。</p></section>'
               if any(inside.values()) else "")
    buttons = [f'<button data-key="all" aria-pressed="true">全部 {total}</button>']
    for key, title in STATUS.items():
        number = report["totals"][key]
        buttons.append(f'<button data-key="{key}" aria-pressed="false">{title} {number}</button>')
    coverage = []
    for key, item in report["coverage"].items():
        value = f'{item["checked"]} / {item["observed"]}' if item["observed"] else "无可计项"
        coverage.append(f'<span>{GROUP[key]}　<b>{value}</b></span>')
    count = report.get("stockedAtAir", 0)
    air = risk_links(r for r in report["rows"] if "target_air" in r["flags"])
    warning = (f'<section class="risk"><b>暂停升级 · {count} 处原有物品的容器位置已读到空气</b>'
               f'<p>这些位置计入未核实。请保留原档，检查缺失的模组和物品去向。无法据此判定永久损失。</p>{air}</section>'
               if count else "")
    missing = report.get("missingSlots", {})
    pending = missing.get("total", 0) - missing.get("possibleMoves", 0)
    if pending:
        refs = risk_links(r for r in report["rows"] if r.get("missingAtSlot") and not r.get("possibleMove"))
        warning += (f'<section class="risk"><b>暂停升级 · 原槽未见物品，{pending} 个槽位需追查</b>'
                    '<p>两端库存可读，目标原槽为空。请保留原档，先结合下方机器/窑炉记录排查正常加工消耗或移位。'
                    '含内层库存的物品可能计入未核实，即使直接差异为零也要检查。</p>'
                    f'{refs}</section>')
    for kind, label in (("unread", "目标主仓未读出"), ("empty", "目标主仓为空")):
        number = report.get("innerRisk", {}).get(kind, 0)
        if number:
            refs = risk_links(r for r in report["rows"] if r.get("innerRisk") == kind)
            warning += (f'<section class="risk"><b>暂停升级 · {number} 个槽位外层仍在，{label}</b>'
                        '<p>来源主仓有物品。请保留原档，在旧版副本取出物品，再测试升级和重启。</p>'
                        f'{refs}</section>')
    if report.get("legacyConflicts"):
        different = report.get("conflictingSlots", 0)
        detail = f"<p>同格不同 · {different} 个内槽的物品标识或数量不同。</p>" if different else ""
        warning += (f'<section class="risk"><b>暂停升级 · {report["legacyConflicts"]} 个外槽发现旧背包库存字段</b>'
                    f'{detail}<p>下方背包对照的两列均来自目标存档。只核对标识和数量，不验证附魔或可用性。'
                    '请在副本中验证能否取出。不要直接合并或覆盖。</p></section>')
    stocked = report.get("lootTables", {}).get("stockedToTable", 0)
    if stocked:
        warning += (f'<section class="risk"><b>暂停升级 · {stocked} 处原有物品的容器仅见目标战利品表</b>'
                    '<p>请保留原档，核对原物品去向。不要直接开箱写回。</p></section>')
    if not warning and report["totals"]["unverified"]:
        warning = (f'<section class="notice"><b>仍有 {report["totals"]["unverified"]} 项待核实 · 请勿只看磁盘读数</b>'
                   '<p>当前未触发置顶暂停条件，但待核实项不能按安全处理，退出码 0 也不代表关服无异常。'
                   '请同时检查 <code>logs/latest.log</code> 和下方读取范围。</p></section>')
    ordered = sorted(report["rows"], key=lambda row: ("target_air" not in row["flags"],
                                                      not (row.get("missingAtSlot") and not row.get("possibleMove")),
                                                      not row.get("innerRisk"),
                                                      not row.get("loot", {}).get("stockedToTable"),
                                                      not row.get("backpackRecords"),
                                                      row.get("loot", {}).get("status") in ("same", "target_only"),
                                                      list(STATUS).index(row["status"])))
    rows = "".join(map(row_html, ordered)) or "<p>没有可列出的库存。请核对输入目录和缺读范围。</p>"
    marker_count = len(report["placeholderRules"]) if local else report["placeholderRules"]
    seed = "种子相同仍无法证明世界同源" if report["seedCheck"] == "same" else "无法核对种子"
    check = observations(report["source"], "来源", local) + observations(report["target"], "目标", local)
    missing_cnt = report.get("missingSlots", {}).get("total", 0) - report.get("missingSlots", {}).get("possibleMoves", 0)
    inner_risk = report.get("innerRisk", {})
    risk_parts = [f"{label} {val}" for label, val in (
        ("直接差异", report["totals"]["changed"]),
        ("占位", report["totals"]["placeholder"]),
        ("原位变空气", count),
        ("原槽未见", missing_cnt),
        ("内层未读出", inner_risk.get("unread", 0)),
        ("内层为空", inner_risk.get("empty", 0)),
        ("旧背包字段", report.get("legacyConflicts", 0)),
        ("原有物变战利品表", stocked),
    ) if val]
    risk_text = "、".join(risk_parts) if risk_parts else "未触发置顶库存风险"
    loot_groups = report.get("lootTables", {}).get("groups", 0)
    layers = (f'<section class="layers"><b>分层概览</b>'
              f'<div><span>① 实际库存风险与差异：<b>{risk_text}</b></span></div>'
              f'<div><span>② 外层/记录未核实：<b>{report["totals"]["unverified"]}</b> 项'
              f'（内层未核实 {inside.get("unknown", 0)}）</span>　'
              f'<span>③ 自然生成战利品表容器：<b>{loot_groups}</b> 组</span></div>'
              '<small>各指标统计口径不同，不作跨项相加；未知与未读出均不计为安全或已丢失。</small></section>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';script-src 'unsafe-inline';base-uri 'none'">
<title>MCBridge · 存档差异</title><style>{CSS}</style></head>
<body><main><header><b>MCBridge</b><span>{mode}</span></header>
<h1>存档中哪些物品变了？</h1>
{warning}
{layers}
{kiln_html(report)}
{furnace_html(report)}
{moves_html(report.get("possibleMoves"))}
{balance_html(report.get("quantityBalance"))}
{loot_html(report)}
{summary}
<p>按原位置和槽位对照两份离线副本。{seed}，来源应是从未用新版打开过的原始旧档，请确认来自同一快照。位置变化不代表物品已永久丢失。</p>
<nav aria-label="按结果筛选">{''.join(buttons)}</nav>
<p class="scope">下列比例只针对来源里已枚举的库存和物品堆。查到差异也算完成核对。全世界资产总量未知，无法给出保留率。</p>
<div class="counts">{''.join(coverage)}</div>
<h2>逐项核对</h2><p>每行对应一个直接槽位，或一组空库存、无法逐槽比对的记录。冲突项与占位均不计入相符。</p>
<output aria-live="polite">显示 {total} 条</output>{rows}
<h2>读取范围与下一步</h2><div class="pair">{check}</div>
<footer>指定了 {marker_count} 个占位标识。只在运行时出现的占位可能无法从磁盘识别。仅查已识别的库存和部分电炉储能，未验证存储网络、机器功能、任务或实际取用。磁盘无差异不代表关服正常，请同步检查 <code>logs/latest.log</code> 与上方待核实项。升级前请独立备份。</footer>
</main><script>{SCRIPT}</script></body></html>"""


CSS = """
*{box-sizing:border-box}body{margin:0;color:#193235;background:#f4f6f5;font:15px/1.65 "Microsoft YaHei UI",sans-serif}
main{max-width:1040px;margin:auto;padding:32px 24px 50px;overflow-wrap:anywhere}
header,.head,.counts,nav{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header,.head{justify-content:space-between}header{border-bottom:1px solid #c0d5d1;padding-bottom:14px;font-size:13px}
header b{font:700 19px Consolas,monospace;color:#075e52}h1{font-size:clamp(26px,4vw,40px);line-height:1.2;margin:28px 0 12px}
h2{margin:24px 0 5px;font-size:21px}h3{font-size:17px;margin:8px 0}
p,footer,output{color:#516669;margin:6px 0 10px}nav{margin:20px 0}
button{font:inherit;font-size:14px;color:inherit;padding:7px 12px;background:white;border:1px solid #b8ceca;border-radius:7px;cursor:pointer}
button[aria-pressed=true]{background:#163f42;color:white;border-color:#163f42}
.counts{justify-content:space-between;background:#e1eee9;padding:13px 18px;border-radius:9px;font-size:14px}
article,section{min-width:0;background:white;border:1px solid #d0dfdb;border-radius:10px;padding:16px 20px;margin-top:12px}
section.risk{background:#fff4eb;border-left:5px solid #a9321d;color:#792611}.risk p{margin-bottom:0}
section.notice{background:#fff8e6;border-left:5px solid #9a6b16;color:#63430e}.notice p{margin-bottom:0}
section.layers{background:#eef5f3;border-left:5px solid #1b5854;font-size:14px}section.layers span{display:inline-block;margin-right:10px}section.layers small{margin-top:4px}
strong,.gaps b{color:#895712}article[data-status=changed] strong,article[data-status=placeholder] strong{color:#a9321d}
article[data-status=aligned] strong{color:#006353}.pair{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.pair>div{min-width:0;padding:10px 12px;background:#f4f7f7;border-radius:6px}small{display:block;color:#506d69}
.balance a,.moves a,.risk a{color:#006456;text-underline-offset:3px}.moves ol{padding-left:22px}.moves li{margin-top:12px}
.balance details{font-size:14px}.balance li{padding:5px 0}
article:target{outline:3px solid #188272;scroll-margin:16px}
.scope,article p,output,footer{font-size:13px}ul{padding-left:20px}li{margin:6px 0}
summary{cursor:pointer;color:#165b55}pre{white-space:pre-wrap;font-size:12px}footer{margin-top:20px}
@media(max-width:660px){main{padding:18px 14px}article,section{padding:14px}.pair{grid-template-columns:1fr;gap:6px}.counts span{width:46%}}
@media print{nav,output{display:none}article[hidden]{display:block}article{break-inside:avoid}}
"""
SCRIPT = """
const buttons=document.querySelectorAll('button'), rows=document.querySelectorAll('article');
for(const link of document.querySelectorAll('.moves a,.balance a,.risk a'))link.addEventListener('click',()=>{
  if(document.getElementById(link.hash.slice(1))?.hidden)buttons[0].click();
});
for(const b of buttons)b.addEventListener('click',()=>{
  for(const other of buttons)other.setAttribute('aria-pressed',String(other===b));
  let count=0;
  for(const r of rows){r.hidden=b.dataset.key!=='all'&&b.dataset.key!==r.dataset.status;if(!r.hidden)count++}
  document.querySelector('output').textContent='显示 '+count+' 条';
});
"""
