"""Compare normalized observations from the fixed V07 experiments, not arbitrary NBT."""
import re


def digest(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) else None


def amount(value):
    return type(value) is int and value >= 0


def valid_stack(stack):
    if not isinstance(stack, list) or len(stack) != 5:
        return False
    item, count, label, damage, enchants = stack
    return (isinstance(item, str) and item and amount(count) and count > 0
            and (label is None or isinstance(label, str))
            and (damage is None or amount(damage))
            and isinstance(enchants, dict) and all(amount(v) for v in enchants.values()))


def show(value):
    if value is None:
        return "无"
    if isinstance(value, dict):
        return "、".join(f"{key} {value[key]}" for key in sorted(value)) or "无"
    return str(value)


def compare_slots(case):
    left, right = case.get("before"), case.get("after")
    if not all(isinstance(side, dict) and isinstance(side.get("block"), str)
               and side["block"] for side in (left, right)):
        return "unknown", "未取得两端的方块记录"
    if left["block"] != right["block"]:
        return "changed", f"方块 {left['block']} → {right['block']}"
    a, b = left.get("slots"), right.get("slots")
    if not all(isinstance(x, list) and x and all(map(valid_stack, x)) for x in (a, b)):
        return "unknown", "槽位读数不完整"
    if len(a) != len(b):
        return "changed", f"槽位记录数 {len(a)} → {len(b)}，请核对位置"
    details = [f"{left['block']} · 件数 {sum(x[1] for x in a)} → {sum(x[1] for x in b)}"]
    fields = ("标识", "数量", "名称", "损耗", "附魔")
    for index, (old, new) in enumerate(zip(a, b)):
        diff = [f"{field} {show(x)} → {show(y)}" for field, x, y in zip(fields, old, new) if x != y]
        if diff:
            details.append(f"槽 {index} · " + "，".join(diff))
    return ("changed" if len(details) > 1 else "matched"), "\n".join(details)


def compare_glass(case):
    """Only the observed one-sand-to-one-glass line. Count unfinished stock once."""
    initial, final, expected, feed = (case.get(k) for k in ("initial", "final", "expected", "feed"))
    if not all(map(amount, (initial, final, expected, feed))):
        return "unknown", "缺首批基准或有效的木桶、投料读数，无法确认历史损失"
    intro = f"木桶 {initial} → {final} 块，净增 {final - initial} 块。本批投料 {feed} 块"
    if initial != expected:
        gap = expected - initial
        return "changed", f"{intro}。首批{'少' if gap > 0 else '多'} {abs(gap)} 块，基准 {expected} 块"
    places = {"1,101,0": "进料漏斗", "1,100,0": "电炉", "1,99,0": "出料漏斗"}
    buffered = case.get("buffer")
    if not isinstance(buffered, list):
        return "unknown", f"{intro}。未核对炉内和漏斗"
    remaining, notes = 0, []
    for row in buffered:
        if (not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], str)
                or row[0] not in places or row[1] not in ("minecraft:sand", "minecraft:glass")
                or not amount(row[2]) or not row[2]):
            return "unknown", f"{intro}。存在未识别的库存"
        location, item, count = row
        remaining += count
        notes.append(f"{places[location]}有 {count} 块{'沙子' if item == 'minecraft:sand' else '玻璃'}")
    if final + remaining != initial + feed:
        return "changed", f"{intro}。含中途库存共 {final + remaining} 块，预期 {initial + feed} 块"
    if remaining:
        return "pending", f"{intro}。{'，'.join(notes)}，待完工及出料复测"
    return "matched", f"{intro}。两批数量相符，不能据此确认机器仍可运行"


def evaluate(data):
    if not isinstance(data, dict) or data.get("schema") != "mcbridge.readings/1":
        raise ValueError("不支持的读数版本")
    cases = data.get("cases")
    if not isinstance(cases, list):
        raise ValueError("需要 cases 数组")
    results, seen = [], set()
    for case in cases:
        if (not isinstance(case, dict) or not isinstance(case.get("id"), str)
                or not case["id"] or case["id"] in seen):
            raise ValueError("读数编号为空或重复")
        seen.add(case["id"])
        refs = {key: digest(case.get(key)) for key in ("sourceRegion", "targetRegion")}
        position = case.get("position")
        if not (isinstance(position, list) and len(position) == 3 and all(type(x) is int for x in position)):
            position = None
        coverage = case.get("coverage")
        if (isinstance(coverage, dict) and amount(coverage.get("full")) and amount(coverage.get("oldFull"))
                and 0 <= coverage["oldFull"] <= coverage["full"] and coverage["full"] > 0):
            coverage = {k: coverage[k] for k in ("full", "oldFull")}
        else:
            coverage = None
        if case.get("placeholder", False) is not False:
            status, detail = "unknown", "占位或标记异常，不能确认原物品仍然可用"
        elif case.get("kind") == "slots":
            status, detail = compare_slots(case)
        elif case.get("kind") == "glass":
            status, detail = compare_glass(case)
        else:
            status, detail = "unknown", "未支持的观测类型"
        if not (all(refs.values()) and position and coverage):
            if status == "matched":
                status = "unknown"
            detail += "\n缺少区域指纹、坐标或覆盖范围，待核实"
        results.append({"id": case["id"], "title": str(case.get("title") or case["id"]),
                        "position": position, "coverage": coverage, **refs,
                        "status": status, "detail": detail})
    return results
