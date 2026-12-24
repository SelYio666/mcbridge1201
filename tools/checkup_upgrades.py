#!/usr/bin/env python3
"""联网查询 Modrinth：每个模组有没有目标版本的官方新版。只写 --out 文件，不改模组目录。

查询只发送各 jar 的 SHA-512，不上传文件或路径。结果交给离线的 checkup.py --upgrades 读取。
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import urllib.request

sys.dont_write_bytecode = True
from checkup_instances import entry_type, plain_path

API = "https://api.modrinth.com/v2"
AGENT = "SelYio666/mcbridge1201 checkup-upgrades (github.com/SelYio666/mcbridge1201)"
BATCH = 100


def post(path, body, opener=None):
    request = urllib.request.Request(API + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "User-Agent": AGENT})
    with (opener or urllib.request.urlopen)(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def hashes(path):
    sha256, sha512 = hashlib.sha256(), hashlib.sha512()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha256.update(chunk)
            sha512.update(chunk)
    return sha256.hexdigest(), sha512.hexdigest()


def classify(jars, known, updates):
    """jars: [(name, sha256, sha512)]. known/updates: Modrinth answers keyed by sha512."""
    rows = []
    for name, sha256, sha512 in jars:
        row = {"file": name, "sha256": sha256}
        current, newer = known.get(sha512), updates.get(sha512)
        if not isinstance(current, dict):
            row["status"] = "unlisted"
        elif isinstance(newer, dict):
            row.update(status="official", project=current.get("project_id"),
                       version=newer.get("version_number"), versionId=newer.get("id"),
                       current=newer.get("id") == current.get("id"))
        else:
            row.update(status="none", project=current.get("project_id"))
        rows.append(row)
    return rows


def lookup(jars, minecraft, loader, opener=None):
    known, updates = {}, {}
    digests = [j[2] for j in jars]
    for i in range(0, len(digests), BATCH):
        part = digests[i:i + BATCH]
        known.update(post("/version_files", {"hashes": part, "algorithm": "sha512"}, opener))
        updates.update(post("/version_files/update", {
            "hashes": part, "algorithm": "sha512", "loaders": [loader], "game_versions": [minecraft]}, opener))
    # The update endpoint answers with the same version when it already fits the target
    # (classify marks that as current=True).
    return classify(jars, known, updates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mods", type=Path, required=True, help="模组目录（只读）")
    parser.add_argument("--minecraft", default="1.21.1", help="目标游戏版本，默认 1.21.1")
    parser.add_argument("--loader", default="fabric", help="目标加载器，默认 fabric")
    parser.add_argument("--out", type=Path, required=True, help="写出的 mcbridge.upgrades/1 JSON")
    args = parser.parse_args()
    try:
        folder = plain_path(args.mods, "directory")
        files = sorted(p for p in folder.iterdir() if p.suffix == ".jar" and entry_type(p) == "file")
        if not files:
            raise ValueError(f"目录里没有 jar：{folder}")
        jars = [(p.name, *hashes(p)) for p in files]
        rows = lookup(jars, args.minecraft, args.loader)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    record = {"schema": "mcbridge.upgrades/1", "source": "modrinth",
              "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "target": {"minecraft": args.minecraft, "loader": args.loader}, "artifacts": rows}
    args.out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", "utf-8")
    counts = {k: sum(r["status"] == k for r in rows) for k in ("official", "none", "unlisted")}
    print(f"共 {len(rows)} 个 · 有官方新版 {counts['official']} · 无新版 {counts['none']} "
          f"· Modrinth 未收录 {counts['unlisted']} · 已写入 {args.out}")


if __name__ == "__main__":
    main()
