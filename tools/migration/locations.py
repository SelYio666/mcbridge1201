"""Opt-in source positions for the preflight report. Never serialize raw NBT or filenames."""
from html import escape

from . import electric, furnace_line, kiln
from .nested import MESSAGES, walk
from .world import IDENTIFIER

KINDS = {"Inventory": "随身库存", "EnderItems": "末影库存"}
SLOTS = {-106: "副手", 100: "靴子", 101: "护腿", 102: "胸甲", 103: "头盔"}


def classify(name, declarations):
    if not IDENTIFIER.fullmatch(name):
        return "review"
    namespace = name.partition(":")[0]
    return "vanilla" if namespace == "minecraft" else declarations.get(namespace, "absent")


def advice(status, flags, holder):
    actions = []
    if "storage_network" in flags:
        actions.append("在旧版终端核对网络存量并试取，检查独立存储。")
    if "nested_storage" in flags:
        actions.append("打开检查内层，单独清点并转存重要物品。")
    if "possible_placeholder" in flags or "placeholder" in flags:
        actions.append("疑似占位，先恢复旧环境验证能否取出。")
    if status == "absent":
        actions.append("缺少物品同名声明，换箱仍有风险。核对原模组和转换说明。")
    elif status in ("alias", "nested", "review"):
        actions.append("先核实物品提供者和版本，再试取。")
    elif holder not in ("direct", "vanilla", None):
        actions.append("在旧版副本中转存到独立原版箱，保存重启后复核。")
    if status == "direct":
        actions.append("检查新版注册名、数量和属性，验证能否取用。")
    return "".join(actions) or "在副本中核对原槽位。"


def contents(item, declarations):
    store = item["inner"]
    result = {"state": store["state"]}
    if store["state"] != "read":
        return result
    result["rows"] = []
    for path, child in walk(item):
        if not path:
            continue
        fields = child["attributes"]
        entry = {"path": [item["slot"], *path], "id": child["id"], "count": child["count"],
                 "status": classify(child["id"], declarations), "flags": child["flags"],
                 "fields": {k: fields[k] for k in ("name", "damage", "enchants", "stored")} if fields else None}
        if "inner" in child:
            entry["innerState"] = child["inner"]["state"]
            entry["innerStacks"] = len(child["inner"]["items"]) if entry["innerState"] == "read" else None
        result["rows"].append(entry)
    return result


def collect(audit, declarations):
    records = []

    def add(key, name, items):
        kind = key[0]
        block = kind == "container"
        holder = classify(name, declarations) if block else None
        found = []
        for item in items or ():
            status = classify(item["id"], declarations)
            flags = item["flags"]
            if holder in (None, "vanilla") and status == "vanilla" and not flags:
                continue
            found.append({"slot": item["slot"], "id": item["id"], "count": item["count"],
                          "status": status, "flags": flags, "action": advice(status, flags, holder)})
            if "inner" in item:
                found[-1]["inner"] = contents(item, declarations)
        if not found and holder in (None, "vanilla") and items is not None:
            return
        record = {"kind": kind, "items": found if items is not None else None}
        if block:
            _, dim, (x, y, z) = key
            record.update(dimension=dim, position=[x, y, z], holder=name, holderStatus=holder,
                          stale=(dim, x // 16, z // 16) in audit.unconverted)
        else:
            record.update(actor=key[1][:16], stale=key[1] in audit.older_players)
        if items is None:
            action = "内部未核实。请在旧版副本中打开核对，不能按空库存处理。"
        elif not found:
            action = "直接槽位未见物品，仍需检查升级件和模组自有数据。"
        elif holder == "absent":
            action = "容器缺少同名声明。先在旧版副本中逐槽检查，优先转存重要物品。"
        elif holder not in (None, "vanilla", "direct"):
            action = "先复核容器提供者，确认内部数据是否支持迁移。"
        else:
            action = "检查以下物品，原槽位仅用于定位。"
        record["action"] = action
        urgent = holder == "absent" or any(
            s["status"] == "absent" or any(c["status"] == "absent" for c in s.get("inner", {}).get("rows", ()))
            for s in found)
        if key in audit.kilns:
            value = record["kiln"] = audit.kilns[key]
            record["action"] = kiln.ADVICE + action
            urgent = urgent or value is None or value["sand"] > 0
        if key in audit.power:
            energy = audit.power[key]
            state = electric.input_state(energy, items)
            record["furnace"] = {"state": state, "energy": energy}
            record["action"] = electric.ADVICE[state] + action
            urgent = urgent or state in ("stacked", "unknown")
            if key in audit.lines:
                line = audit.lines[key]
                record["furnace"]["line"] = line
                if line["upper"] or line["lower"] or not line["matched"]:
                    urgent = True
                    record["action"] = "先停止上料，检查相邻漏斗、进出料设置和收集木桶。" + record["action"]
        record["priority"] = "first" if urgent else "review"
        records.append(record)

    for key, (name, items) in audit.groups.items():
        add(key, name, items)
    for key, name in audit.unknown_positions.items():
        if classify(name, declarations) != "vanilla":
            add(key, name, None)
    return sorted(records, key=lambda r: (r["priority"], r["kind"], r.get("dimension", ""),
                                          r.get("position", []), r.get("actor", "")))


def slot_label(kind, slot):
    if kind == "Inventory":
        if slot in SLOTS:
            return f'{SLOTS[slot]} · 槽 {slot}'
        if 0 <= slot <= 8:
            return f'快捷栏第 {slot+1} 格 · 槽 {slot}'
    return f"槽 {slot}"


def render_inner(inner, labels):
    if inner["state"] != "read":
        return f'<p class="inside">{MESSAGES[inner["state"]]}</p>'
    lines = []
    for child in inner["rows"]:
        path = " → ".join(map(str, child["path"]))
        fields = child["fields"]
        notes = [labels[child["status"]]]
        if child["status"] == "absent":
            notes.append("物品本身有缺口，请核对模组，换箱仍有风险")
        if fields is None:
            notes.append("属性未核实")
        else:
            if fields["name"] is not None:
                notes.append("名称 " + str(fields["name"]))
            if fields["damage"]:
                notes.append("损耗 " + str(fields["damage"]))
            for key, title in (("enchants", "附魔"), ("stored", "书本附魔")):
                notes.extend(f"{title} {k} {v}" for k, v in sorted(fields[key].items()))
        if "innerState" in child:
            if child["innerState"] != "read":
                notes.append(MESSAGES[child["innerState"]])
            elif child["innerStacks"] == 0:
                notes.append("已读主仓无物品记录")
        label = f'槽 {path}　{child["id"]} × {child["count"]}'
        lines.append(f'<li><b>{escape(label)}</b><br>{escape(" · ".join(notes))}</li>')
    if not lines:
        return '<p class="inside">已读主仓无物品记录，其他仓位未检查。</p>'
    return '<ul class="inside">' + "".join(lines) + "</ul>"


def render(records, status):
    labels = {**status, "vanilla": "原版"}
    parts = []
    for record in records:
        kind = record["kind"]
        if kind == "container":
            x, y, z = record["position"]
            title = f'{record["dimension"]}　X {x}　Y {y}　Z {z}'
            source = f'{record["holder"]} · {labels[record["holderStatus"]]}'
            if "kiln" in record:
                source += " · " + kiln.describe(record["kiln"])
            if "furnace" in record:
                energy = record["furnace"]["energy"]
                source += f" · 储能 {energy}" if energy is not None else " · 储能未核实"
        else:
            title = KINDS[kind]
            source = "角色摘要 " + record["actor"]
        note = "优先复查" if record["priority"] == "first" else "待复查"
        stale = "版本与世界不一致，需核对旧记录。" if record["stale"] else ""
        parts.append(f'<article><h3>{escape(title)} <small>{note}</small></h3>'
                     f'<b>{escape(source)}</b><p>{stale}{escape(record["action"])}</p>')
        line = record.get("furnace", {}).get("line")
        if line:
            parts.append('<p>上漏斗 / 炉内输入 / 炉内输出 / 下漏斗 / 木桶（件，? 表示未读出）<br>'
                         + escape(furnace_line.describe(line)) + '</p>')
        for item in record["items"] or ():
            line = f'{slot_label(kind, item["slot"])}　{item["id"]} × {item["count"]}'
            parts.append(f'<p class="stack"><b>{escape(line)}</b> · {labels[item["status"]]}'
                         f'<br>{escape(item["action"])}</p>')
            if "inner" in item:
                parts.append(render_inner(item["inner"], labels))
        parts.append("</article>")
    content = "".join(parts) or "<p>本次没有可列出的定位记录，仍需检查未覆盖范围。</p>"
    return f"""<h2>旧版副本处理清单 · {len(records)} 组</h2>
<p>先独立备份。只在旧版副本操作，保留原档。用页面查找定位注册名。槽号沿用存档记录，从 0 开始，
可能与双箱或模组菜单的顺序不同。箭头从外到内，例如 0 → 5 表示外层第 0 槽所装物品的内部第 5 槽。
随身与末影库存按角色摘要区分。普通原版容器仅列相关槽位。</p>{content}"""
