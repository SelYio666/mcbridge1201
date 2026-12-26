#!/usr/bin/env python3
"""离线核对静态计划、实例目录或已提取的实验读数。只向标准输出写报告。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from checkup_instances import directory_status, discover, plain_path
from checkup_readings import digest, evaluate
from checkup_report import render

ROOT = Path(__file__).resolve().parents[1]
DEMO = {
    "plan": "9ebfa5e98d1882a64881a8c34981012f8e54398b50d52d344250be9138ce5316",
    "readings": "98c2e0e2f7d0c977909dbef1f3c00acb249da774e11cd39d27ca10bca92640f2",
}
BUCKETS = {
    "clean_static": "cleanStatic",
    "blocked_static": "blockedStatic",
    "wrong_loader": "wrongLoader",
    "needs_dependency": "needsDependency",
    "needs_namespace_index": "needsNamespaceIndex",
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("输入 JSON 有重复字段")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("无效的 JSON 数值")


def load_input(path, role, report):
    raw = plain_path(path, "file").read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()
    if report["mode"] == "demo" and DEMO[role] != fingerprint:
        raise ValueError("演示输入指纹改变，请复核原始文件")
    report["sources"][role] = fingerprint
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object,
                      parse_constant=reject_constant)


def credible_clean(item):
    # A multi-loader artifact may contain inactive Forge references. Respect Analyzer's
    # decision there, but never accept a clean row with an explicit blocking count.
    counts = item.get("counts", {})
    blocking = ("missingClass", "missingMember", "descMismatch", "missingApiClass",
                "missingApiMember", "mixinTargetsUnresolved", "mixinInjectionsUnresolved",
                "unmappedNamespaceRefs", "externalPackages", "scanErrors")
    return (item.get("stage") == "ANALYZED" and digest(item.get("sha256"))
            and isinstance(item.get("file"), str) and item["file"].strip()
            and isinstance(counts, dict)
            and all(type(counts.get(k, 0)) is int and counts.get(k, 0) == 0 for k in blocking))


def static_plan(data):
    """Recount legacy plans from individual verdicts. Never expose local target paths."""
    if not isinstance(data, dict) or not isinstance(data.get("artifacts"), list):
        raise ValueError("需要含 artifacts 数组的静态计划")
    if data.get("schemaVersion") != "0.1-draft":
        raise ValueError("不支持的静态计划版本")
    counts = dict.fromkeys([*BUCKETS.values(), "unknown"], 0)
    rows = []
    for raw in data["artifacts"]:
        item = raw if isinstance(raw, dict) else {}
        verdict = item.get("verdict")
        bucket = BUCKETS.get(verdict, "unknown") if isinstance(verdict, str) else "unknown"
        if bucket == "cleanStatic" and not credible_clean(item):
            bucket = "unknown"
        counts[bucket] += 1
        rows.append({"file": re.split(r"[/\\]", str(item.get("file") or "未标名"))[-1],
                     "sha256": digest(item.get("sha256")), "category": bucket})
    counts["artifacts"] = len(rows)
    reported = data.get("summary")
    prior = reported.get("cleanStatic") if isinstance(reported, dict) else None
    size = reported.get("artifacts") if isinstance(reported, dict) else None
    target = data.get("target") or {}
    if not isinstance(target, dict):
        raise ValueError("静态计划 target 无效")
    return {"schemaVersion": data["schemaVersion"], "summary": counts,
            "reportedCleanStatic": prior if type(prior) is int else None,
            "reportedArtifacts": size if type(size) is int else None,
            "target": {k: target.get(k) for k in ("minecraft", "loader") if isinstance(target.get(k), str)},
            "rows": rows}


UPGRADE_STATUS = ("official", "none", "unlisted")


def apply_upgrades(plan, data):
    """Attach an offline Modrinth lookup to plan rows by SHA-256. Never trusts file names."""
    if not isinstance(data, dict) or data.get("schema") != "mcbridge.upgrades/1":
        raise ValueError("需要 mcbridge.upgrades/1 格式的官方新版查询结果")
    target = data.get("target") if isinstance(data.get("target"), dict) else {}
    if any(target.get(k) != plan["target"].get(k) for k in ("minecraft", "loader")):
        raise ValueError("官方新版查询的目标版本与静态计划不一致")
    found = {}
    for item in data.get("artifacts") if isinstance(data.get("artifacts"), list) else []:
        if isinstance(item, dict) and digest(item.get("sha256")) and item.get("status") in UPGRADE_STATUS:
            found[item["sha256"]] = item
    counts = dict.fromkeys(("replace", "migrate", "try", "unchecked"), 0)
    for row in plan["rows"]:
        hit = found.get(row["sha256"]) if row["sha256"] else None
        if hit is None:
            action = "unchecked"
        elif hit["status"] == "official":
            action = "replace"
            version = hit.get("version")
            row["officialVersion"] = str(version) if isinstance(version, (str, int)) else "版本号未知"
            if hit.get("current") is True:
                row["currentSupportsTarget"] = True
        else:
            action = "try" if row["category"] == "cleanStatic" else "migrate"
        if hit is not None:
            row["modrinth"] = hit["status"]
            if type(hit.get("inPack")) is bool:
                row["inPack"] = hit["inPack"]
        row["action"] = action
        counts[action] += 1
    blocking = sum(r["action"] != "replace" and r["category"] in ("blockedStatic", "wrongLoader")
                   for r in plan["rows"])
    fetched = data.get("fetchedAt")
    plan["upgrades"] = {"summary": counts, "blockingLeft": blocking,
                        "fetchedAt": fetched if isinstance(fetched, str) else None}
    pack = data.get("pack")
    if isinstance(pack, dict) and isinstance(pack.get("slug"), str):
        added = pack.get("added") if isinstance(pack.get("added"), list) else []
        plan["upgrades"]["pack"] = {
            "slug": pack["slug"], "version": str(pack.get("version") or "版本未知"),
            "added": [str(a.get("title") or a.get("project")) for a in added if isinstance(a, dict)],
            "dropped": sum(r.get("inPack") is False for r in plan["rows"])}


def upgrades_only(data):
    """No static plan (no Java, no target jars): list the lookup by itself."""
    if not isinstance(data, dict) or data.get("schema") != "mcbridge.upgrades/1":
        raise ValueError("需要 mcbridge.upgrades/1 格式的官方新版查询结果")
    target = data.get("target") if isinstance(data.get("target"), dict) else {}
    rows = []
    for item in data.get("artifacts") if isinstance(data.get("artifacts"), list) else []:
        if not (isinstance(item, dict) and item.get("status") in UPGRADE_STATUS):
            continue
        row = {"file": re.split(r"[/\\]", str(item.get("file") or "未标名"))[-1],
               "sha256": digest(item.get("sha256")), "modrinth": item["status"],
               "action": "replace" if item["status"] == "official" else "check"}
        if item["status"] == "official":
            version = item.get("version")
            row["officialVersion"] = str(version) if isinstance(version, (str, int)) else "版本号未知"
            if item.get("current") is True:
                row["currentSupportsTarget"] = True
        if type(item.get("inPack")) is bool:
            row["inPack"] = item["inPack"]
        rows.append(row)
    result = {"target": {k: target.get(k) for k in ("minecraft", "loader") if isinstance(target.get(k), str)},
              "summary": {"artifacts": len(rows), "replace": sum(r["action"] == "replace" for r in rows),
                          "check": sum(r["action"] == "check" for r in rows)},
              "fetchedAt": data.get("fetchedAt") if isinstance(data.get("fetchedAt"), str) else None,
              "rows": rows}
    pack = data.get("pack")
    if isinstance(pack, dict) and isinstance(pack.get("slug"), str):
        added = pack.get("added") if isinstance(pack.get("added"), list) else []
        result["pack"] = {"slug": pack["slug"], "version": str(pack.get("version") or "版本未知"),
                          "added": [str(a.get("title") or a.get("project")) for a in added if isinstance(a, dict)],
                          "dropped": sum(r.get("inPack") is False for r in rows)}
    return result


def conclusion(report):
    counts = report.get("static", {}).get("summary", {})
    checks = {row["status"] for row in report.get("checks", [])}
    upgrades = report.get("static", {}).get("upgrades")
    blocked = (upgrades["blockingLeft"] if upgrades
               else any(counts.get(k) for k in ("blockedStatic", "wrongLoader")))
    if upgrades and upgrades["summary"]["unchecked"]:
        blocked = blocked or any(counts.get(k) for k in ("blockedStatic", "wrongLoader"))
    if ("changed" in checks or blocked
            or report.get("directoryStatus") == "blocked"):
        return "stop"
    plan = report.get("static", {})
    if (not checks or "unknown" in checks or report.get("directoryStatus") in ("conflict", "unknown")
            or plan.get("reportedArtifacts") != counts.get("artifacts")
            or plan.get("reportedCleanStatic") != counts.get("cleanStatic")
            or not all(plan.get("target", {}).get(k) for k in ("minecraft", "loader"))
            or not counts.get("artifacts") or counts["cleanStatic"] != counts["artifacts"]):
        return "unknown"
    # This reader cannot verify a whole world or live gameplay.
    return "partial"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, help="MCBridge analyze 生成的静态 plan.json")
    parser.add_argument("--root", type=Path, help="游戏根目录，仅读取候选目录和标记信息")
    parser.add_argument("--readings", type=Path, help="按 mcbridge.readings/1 提取的读数 JSON")
    parser.add_argument("--upgrades", type=Path,
                        help="checkup_upgrades.py 写出的官方新版查询结果；可单独用，也可与 --plan 同用")
    parser.add_argument("--demo", action="store_true", help="回放内置 p0 和 V07，不能混用其他输入")
    parser.add_argument("--format", choices=("text", "json", "html"), default="text", help="默认 text")
    args = parser.parse_args()
    if args.demo:
        if args.plan or args.readings or args.root or args.upgrades:
            parser.error("演示不能与其他输入混用")
        args.plan = ROOT / "runs/p0-fabric-target/plan.json"
        args.readings = ROOT / "fixtures/checkup/observations.json"
    elif not (args.plan or args.root or args.readings or args.upgrades):
        parser.error("请选择 --demo、--root、--plan、--readings 或 --upgrades")
    try:
        report = {"schema": "mcbridge.checkup/1", "mode": "demo" if args.demo else "review", "sources": {}}
        if args.plan:
            report["static"] = static_plan(load_input(args.plan, "plan", report))
            if args.upgrades:
                apply_upgrades(report["static"], load_input(args.upgrades, "upgrades", report))
        elif args.upgrades:
            report["upgradesOnly"] = upgrades_only(load_input(args.upgrades, "upgrades", report))
        if args.root:
            report["instances"] = discover(args.root)
            report["directoryStatus"] = directory_status(report["instances"])
            listing = json.dumps(report["instances"], sort_keys=True, separators=(",", ":"))
            report["sources"]["directoryListing"] = hashlib.sha256(listing.encode("ascii")).hexdigest()
        if args.readings:
            data = load_input(args.readings, "readings", report)
            report["checks"] = evaluate(data)
            report["readingsSchema"] = data["schema"]
        report["conclusion"] = conclusion(report)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write((render(report, args.format) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
