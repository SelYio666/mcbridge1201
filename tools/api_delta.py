#!/usr/bin/env python3
"""Cluster analyzer damage by API family, with human names, to prioritise compatibility shims.

Inputs:
  --plan   analyzer JSON (one or more artifacts)
  --tiny   intermediary tiny v2 mappings (official -> intermediary)
  --mojmap Mojang client mappings (named -> official)

The intermediary->named table is composed from the two mapping files; symbols that do not
resolve are shown by their intermediary id. Output: Markdown + JSON.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

MOJMAP_LINE = re.compile(r"^(\S+) -> (\S+):$")

FAMILIES = [
    ("fabric-api", ("net/fabricmc/",)),
    ("render/gui", ("net/minecraft/client/", "com/mojang/blaze3d/")),
    ("item/nbt/components", ("net/minecraft/world/item/", "net/minecraft/core/component/",
                             "net/minecraft/nbt/")),
    ("network", ("net/minecraft/network/",)),
    ("world/entity/server", ("net/minecraft/world/level/", "net/minecraft/world/entity/",
                             "net/minecraft/server/")),
    ("registry/tags/resources", ("net/minecraft/core/", "net/minecraft/tags/",
                                 "net/minecraft/resources/")),
    ("data-driven", ("net/minecraft/advancements/", "net/minecraft/loot/",
                     "net/minecraft/world/level/storage/loot/", "net/minecraft/recipes/")),
]


def family_of(named: str) -> str:
    for fam, prefixes in FAMILIES:
        if named.startswith(prefixes):
            return fam
    return "other/unmapped"


def load_tiny(path: Path) -> dict[str, str]:
    obf2inter: dict[str, str] = {}
    jar = None
    if path.suffix == ".jar":
        import zipfile
        jar = zipfile.ZipFile(path)
        text = jar.read("mappings/mappings.tiny").decode("utf-8", "replace")
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.startswith("c\t"):
            parts = line.split("\t")
            if len(parts) >= 3:
                obf2inter[parts[1]] = parts[2]
    return obf2inter


def load_mojmap(path: Path) -> dict[str, str]:
    obf2named: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = MOJMAP_LINE.match(line)
        if m:
            obf2named[m.group(2)] = m.group(1).replace(".", "/")
    return obf2named


def build_names(tiny: Path, mojmap: Path) -> dict[str, str]:
    obf2inter = load_tiny(tiny)
    obf2named = load_mojmap(mojmap)
    inter2named: dict[str, str] = {}
    for obf, inter in obf2inter.items():
        named = obf2named.get(obf)
        if named and inter not in inter2named:
            inter2named[inter] = named
    return inter2named


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="append", required=True)
    ap.add_argument("--tiny", required=True)
    ap.add_argument("--mojmap", required=True)
    ap.add_argument("--out", default="api-delta.md")
    ap.add_argument("--json", default="api-delta.json")
    args = ap.parse_args()

    names = build_names(Path(args.tiny), Path(args.mojmap))
    fam_stats: dict[str, dict] = defaultdict(lambda: {
        "mods": set(), "refs": 0, "symbols": Counter(), "mod_symbols": defaultdict(set)})
    mod_rows = []
    for plan_path in args.plan:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        for art in plan.get("artifacts", []):
            mod = art.get("modId") or art.get("file")
            fam_mod: Counter = Counter()
            for kind, entries in (("missingClass", art.get("missingClass") or []),
                                  ("missingMember", art.get("missingMember") or []),
                                  ("descMismatch", art.get("descMismatch") or [])):
                for e in entries:
                    owner = e.get("owner", "")
                    named = names.get(owner, owner)
                    fam = family_of(named)
                    key = f"{named}#{e.get('name', '')}{e.get('desc', '')} [{kind}]"
                    st = fam_stats[fam]
                    st["mods"].add(mod)
                    st["refs"] += int(e.get("refs", 0) or 0)
                    st["symbols"][key] += int(e.get("refs", 0) or 0)
                    st["mod_symbols"][mod].add(key)
                    fam_mod[fam] += 1
            api_missing = Counter()
            for e in art.get("missingApiClass") or []:
                fam = family_of(e.get("owner", ""))
                api_missing[fam] += 1
            mod_rows.append((mod, art.get("verdict"), art.get("verdict"), dict(fam_mod),
                             dict(api_missing)))

    lines = ["# API 家族聚类（1.21.1 目标）", "",
             "输入：analyzer 输出；名字由 intermediary tiny + Mojang 1.21.1 映射合成。",
             "排序：命中模组数 → 引用总数。", "",
             "| 家族 | 命中模组 | 引用数 | 代表缺失符号（前 5） |", "|---|---|---|---|"]
    order = sorted(fam_stats.items(), key=lambda kv: (-len(kv[1]["mods"]), -kv[1]["refs"]))
    for fam, st in order:
        top = "; ".join(f"{k}×{v}" for k, v in st["symbols"].most_common(5))
        lines.append(f"| {fam} | {len(st['mods'])} | {st['refs']} | {top} |")

    lines += ["", "## 各模组命中（missingClass + missingMember + descMismatch）", "",
              "| mod | 判定 | 家族分布 |", "|---|---|---|"]
    for mod, _old, verdict, fam_mod, api_missing in sorted(mod_rows):
        dist = ", ".join(f"{k}={v}" for k, v in sorted(fam_mod.items(), key=lambda x: -x[1]))
        lines.append(f"| {mod} | {verdict} | {dist} |")

    lines += ["", "## 说明", "",
              "- missingApiClass 是 Fabric API 类缺失（本次未传 --api，属预期噪声，不参与主表）；",
              "- 引用数来自静态字节码扫描，是排序依据，不是运行时命中次数；",
              "- 详细数据见同名 JSON。"]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    data = {"families": {fam: {"mods": sorted(st["mods"]), "refs": st["refs"],
                               "top": st["symbols"].most_common(20)}
                         for fam, st in order},
            "mods": [{"mod": m, "verdict": v, "families": fm} for m, _o, v, fm, _a in mod_rows]}
    Path(args.json).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
