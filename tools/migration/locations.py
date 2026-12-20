"""Opt-in source positions for the preflight report. Never serialize raw NBT or filenames."""
from html import escape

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
        urgent = holder == "absent" or any(s["status"] == "absent" for s in found)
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


def render(records, status):
    labels = {**status, "vanilla": "原版"}
    parts = []
    for record in records:
        kind = record["kind"]
        if kind == "container":
            x, y, z = record["position"]
            title = f'{record["dimension"]}　X {x}　Y {y}　Z {z}'
            source = f'{record["holder"]} · {labels[record["holderStatus"]]}'
        else:
            title = KINDS[kind]
            source = "角色摘要 " + record["actor"]
        note = "优先复查" if record["priority"] == "first" else "待复查"
        stale = "版本与世界不一致，需核对旧记录。" if record["stale"] else ""
        parts.append(f'<article><h3>{escape(title)} <small>{note}</small></h3>'
                     f'<b>{escape(source)}</b><p>{stale}{escape(record["action"])}</p>')
        for item in record["items"] or ():
            line = f'{slot_label(kind, item["slot"])}　{item["id"]} × {item["count"]}'
            parts.append(f'<p class="stack"><b>{escape(line)}</b> · {labels[item["status"]]}'
                         f'<br>{escape(item["action"])}</p>')
        parts.append("</article>")
    content = "".join(parts) or "<p>本次没有可列出的定位记录，仍需检查未覆盖范围。</p>"
    return f"""<h2>旧版副本处理清单 · {len(records)} 组</h2>
<p>先独立备份。只在旧版副本操作，保留原档。用页面查找定位注册名。槽号沿用存档记录，从 0 开始，
可能与双箱或模组菜单的顺序不同。随身与末影库存按角色摘要区分。普通原版容器仅列相关槽位。</p>{content}"""
