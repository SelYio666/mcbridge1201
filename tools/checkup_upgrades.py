#!/usr/bin/env python3
"""联网查询 Modrinth：每个模组有没有目标版本的官方新版。只写 --out 文件，不改模组目录。

查询只发送各 jar 的 SHA-512，不上传文件或路径。结果交给离线的 checkup.py --upgrades 读取。
"""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys
import urllib.parse
import urllib.request
import zipfile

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


def get(path, opener=None, raw=False, limit=64 << 20):
    url = path if path.startswith("https://") else API + path
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with (opener or urllib.request.urlopen)(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"下载内容过大：{url}")
    return data if raw else json.loads(data.decode("utf-8"))


def pack_release(slug, minecraft, loader, opener=None):
    """The modpack's own newest release for the target: which mod projects it ships."""
    if not slug.replace("-", "").replace("_", "").isalnum():
        raise ValueError(f"整合包名称无效：{slug}")
    query = urllib.parse.urlencode({"game_versions": json.dumps([minecraft]),
                                    "loaders": json.dumps([loader])})
    versions = get(f"/project/{slug}/version?{query}", opener)
    if not versions:
        raise ValueError(f"整合包 {slug} 没有 {loader} {minecraft} 版本")
    release = versions[0]
    url = next((f["url"] for f in release["files"] if f.get("primary")), release["files"][0]["url"])
    if not url.startswith("https://cdn.modrinth.com/"):
        raise ValueError("整合包文件不在 Modrinth CDN 上")
    with zipfile.ZipFile(io.BytesIO(get(url, opener, raw=True))) as pack:
        index = json.loads(pack.read("modrinth.index.json"))
    digests = [f["hashes"]["sha512"] for f in index.get("files", [])
               if str(f.get("path", "")).startswith("mods/") and f.get("hashes", {}).get("sha512")]
    projects = set()
    for i in range(0, len(digests), BATCH):
        found = post("/version_files", {"hashes": digests[i:i + BATCH], "algorithm": "sha512"}, opener)
        projects.update(v["project_id"] for v in found.values() if isinstance(v, dict))
    return {"slug": slug, "version": release.get("version_number"), "projects": projects}


def attach_pack(rows, pack, opener=None):
    """Mark which current mods the pack still ships, and list what it added."""
    old = {r["project"] for r in rows if r.get("project")}
    for row in rows:
        if row.get("project"):
            row["inPack"] = row["project"] in pack["projects"]
    added = sorted(pack["projects"] - old)
    titles = {}
    if added:
        ids = urllib.parse.quote(json.dumps(added))
        titles = {p["id"]: p.get("title") for p in get(f"/projects?ids={ids}", opener)}
    return {"slug": pack["slug"], "version": pack["version"],
            "added": [{"project": p, "title": titles.get(p) or p} for p in added]}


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
    parser.add_argument("--pack", help="可选：Modrinth 整合包名称（如 fabulously-optimized），"
                                       "对照它在目标版本的新版保留和去掉了哪些模组")
    args = parser.parse_args()
    pack = None
    try:
        folder = plain_path(args.mods, "directory")
        files = sorted(p for p in folder.iterdir() if p.suffix == ".jar" and entry_type(p) == "file")
        if not files:
            raise ValueError(f"目录里没有 jar：{folder}")
        jars = [(p.name, *hashes(p)) for p in files]
        rows = lookup(jars, args.minecraft, args.loader)
        if args.pack:
            pack = attach_pack(rows, pack_release(args.pack, args.minecraft, args.loader))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    record = {"schema": "mcbridge.upgrades/1", "source": "modrinth",
              "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "target": {"minecraft": args.minecraft, "loader": args.loader}, "artifacts": rows}
    if pack:
        record["pack"] = pack
    args.out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", "utf-8")
    counts = {k: sum(r["status"] == k for r in rows) for k in ("official", "none", "unlisted")}
    print(f"共 {len(rows)} 个 · 有官方新版 {counts['official']} · 无新版 {counts['none']} "
          f"· Modrinth 未收录 {counts['unlisted']} · 已写入 {args.out}")
    if pack:
        dropped = sum(r.get("inPack") is False for r in rows)
        print(f"整合包 {pack['slug']} {pack['version']} · 去掉 {dropped} 个 · 新增 {len(pack['added'])} 个")


if __name__ == "__main__":
    main()
