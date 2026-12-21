"""Compare top-level Fabric files with optional, local Modrinth pack indexes."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import zipfile
import zlib

from .files import Refused, directory, reader
from .regions import children

ID = re.compile(r"[a-z][a-z0-9_-]{1,63}")
CDN = re.compile(r"https://cdn\.modrinth\.com/data/([A-Za-z0-9]+)/versions/"
                 r"[A-Za-z0-9](?:[A-Za-z0-9._+-]|%2[Bb])*/[^/?#]+")
VERSION = re.compile(r"([0-9]{1,6})\.([0-9]{1,6})(?:\.([0-9]{1,6}))?")
LIMIT = 2 << 20
ERRORS = (OSError, ValueError, EOFError, RuntimeError, RecursionError, zipfile.BadZipFile, zlib.error)


def numeric(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if match:
        return tuple(int(s or 0) for s in match.groups())


def term(token, current):
    # The installed version must be stable. A bound may name an earlier prerelease.
    wildcard = re.fullmatch(r"([0-9]{1,6})\.([0-9]{1,6})\.[*xX]", token)
    if wildcard:
        return current[:2] == tuple(map(int, wildcard.groups()))
    match = re.fullmatch(r"(>=|<=|=|>|<|~)?([0-9.]+)(-(?:(?:beta|rc)\.[0-9]{1,6})?)?", token)
    if not match:
        return None
    op, value, prerelease = match.groups()
    want = numeric(value)
    if want is None:
        return None
    # Fabric sorts 1.21.1- and 1.21.1-rc.1 before 1.21.1. Never strip the suffix
    # for equality or exclusive bounds. No ordering between prereleases is needed.
    actual, bound = (current, True), (want, prerelease is None)
    return {None: actual == bound, "=": actual == bound, "<": actual < bound,
            ">": actual > bound, "<=": actual <= bound, ">=": actual >= bound,
            "~": actual >= bound and current[:2] == want[:2]}[op]


def matches(rule, current, *, loader=False):
    current = numeric(current)
    alternatives = rule if isinstance(rule, list) else [rule]
    if not current or not alternatives:
        return "unknown"
    checks = []
    for alt in alternatives:
        if not isinstance(alt, str) or not alt.strip():
            return "unknown"
        # A loader wildcard permits the known loader. For Minecraft we still
        # require evidence of a specific game version or range before promotion.
        if loader and alt.strip(" ") == "*":
            checks.append("match")
            continue
        values = [term(token, current) for token in alt.split()]
        if None in values:
            checks.append("unknown")
        else:
            checks.append("match" if all(values) else "mismatch")
    return next(k for k in ("match", "unknown", "mismatch") if k in checks)


def metadata(archive, key, warnings=None):
    matches = [entry for entry in archive.infolist() if entry.filename == key]
    if len(matches) != 1 or matches[0].file_size > LIMIT or matches[0].compress_size > LIMIT:
        raise ValueError("invalid_metadata_entry")
    if matches[0].compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
        raise ValueError("unsupported_metadata_compression")
    with archive.open(matches[0]) as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("metadata_size")
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                if warnings is None or name != "":
                    raise ValueError("duplicate_metadata")
                warnings.add("duplicate_empty_key")
            result[name] = value
        return result

    text = raw.decode("utf-8-sig")
    try:
        data = json.loads(text, object_pairs_hook=unique)
    except json.JSONDecodeError:
        if warnings is None:
            raise
        # Some local descriptors put literal newlines inside descriptive strings.
        # Keep the discovery evidence, but never promote this to a native match.
        data = json.loads(text, object_pairs_hook=unique, strict=False)
        warnings.add("nonstandard_json_string")
    if not isinstance(data, dict):
        raise ValueError("invalid_metadata")
    return data


def index(pack, version):
    if pack is None:
        return {}, None
    path = Path(pack)
    with reader(directory(path.parent) / path.name) as stream, zipfile.ZipFile(stream) as archive:
        doc = metadata(archive, "modrinth.index.json")
    dependencies = doc.get("dependencies")
    if (doc.get("game") != "minecraft" or not isinstance(dependencies, dict)
            or dependencies.get("minecraft") != version or not numeric(dependencies.get("fabric-loader"))
            or not isinstance(doc.get("files"), list)
            or any(k in dependencies for k in ("forge", "neoforge", "quilt-loader"))):
        raise Refused("整合包清单的游戏版本、加载器或文件列表不匹配")
    rows = {}
    for entry in doc["files"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise Refused("整合包条目无效")
        match = re.fullmatch(r"mods/([^/\\]+\.jar)", entry["path"], flags=re.IGNORECASE)
        if not match:
            continue
        name = match[1]
        if name in rows:
            raise Refused("整合包条目重复")
        urls = entry.get("downloads")
        hashes = entry.get("hashes")
        if not isinstance(urls, list) or not isinstance(hashes, dict):
            raise Refused("缺少下载标识或哈希")
        projects = {m[1] for url in urls if isinstance(url, str) and (m := CDN.fullmatch(url))}
        rows[name] = {"project": next(iter(projects)) if len(projects) == 1 else None,
                      "sha512": hashes.get("sha512"), "size": entry.get("fileSize")}
    return rows, dependencies["fabric-loader"]


def describe(stream, row, version, loader):
    with zipfile.ZipFile(stream) as archive:
        names = set(archive.namelist())
        if "fabric.mod.json" not in names:
            row["loader"] = next((label for key, label in (
                ("META-INF/neoforge.mods.toml", "neoforge"), ("META-INF/mods.toml", "forge"),
                ("quilt.mod.json", "quilt")) if key in names), "unknown")
            row["issue"] = "not_fabric"
            return
        warnings = set()
        doc = metadata(archive, "fabric.mod.json", warnings)
    mod_id, depends = doc.get("id"), doc.get("depends", {})
    provides = doc.get("provides", [])
    if (not isinstance(mod_id, str) or not ID.fullmatch(mod_id) or not isinstance(depends, dict)
            or not isinstance(doc.get("version"), str) or not doc["version"]
            or not isinstance(provides, list) or not all(isinstance(x, str) and ID.fullmatch(x) for x in provides)
            or not all(isinstance(rule, str) or (isinstance(rule, list) and all(isinstance(s, str) for s in rule))
                       for rule in depends.values())):
        raise ValueError("invalid_fabric_metadata")
    row.update(loader="fabric", id=mod_id, provides=provides, modVersion=doc["version"],
               warnings=sorted(warnings),
               requires=depends, minecraft=matches(depends.get("minecraft"), version),
               fabricLoader=matches(depends.get("fabricloader"), loader, loader=True))
    if "mismatch" in (row["minecraft"], row["fabricLoader"]):
        row["issue"] = "version_mismatch"


def scan_mods(folder, version, pack):
    folder = directory(folder)
    manifest, loader = index(pack, version)
    rows = []
    for path in children(folder):
        if path.suffix.lower() != ".jar":
            continue
        row = {"file": path.name, "loader": "unknown", "id": None, "project": None,
               "issue": None, "minecraft": "unknown", "fabricLoader": "unknown",
               "pack": "unlisted" if pack else "not_supplied"}
        rows.append(row)
        try:
            with reader(path) as stream:
                sha = hashlib.sha512()
                while block := stream.read(1 << 20):
                    sha.update(block)
                row["sha512"] = sha.hexdigest()
                entry = manifest.get(path.name)
                if entry:
                    if entry["size"] != stream.tell() or entry["sha512"] != sha.hexdigest():
                        row.update(pack="mismatch", issue="pack_mismatch")
                    else:
                        row.update(pack="verified", project=entry["project"])
                stream.seek(0)
                describe(stream, row, version, loader)
        except Refused:
            raise
        except ERRORS:
            row["issue"] = "unreadable_metadata"
    duplicates = Counter(row["id"] for row in rows if row["id"])
    for row in rows:
        if duplicates[row["id"]] > 1:
            row["issue"] = "duplicate_id"
    return {"minecraft": version, "fabricLoader": loader, "files": rows,
            "missingFromDirectory": sorted(set(manifest) - {row["file"] for row in rows})}


def classify(old, options):
    if old["issue"]:
        return "unknown", old["issue"]
    if not options:
        return "gap", "no_local_match"
    if len(options) != 1:
        return "candidate", "ambiguous_target"
    new = options[0]
    if new["issue"]:
        return ("gap" if new["issue"] == "version_mismatch" else "unknown"), new["issue"]
    if new["id"] != old["id"]:
        return "candidate", "project_or_provided_id_only"
    if new["warnings"] or old["warnings"]:
        return "candidate", "nonstandard_metadata"
    if not new["project"] or old["project"] != new["project"]:
        return "candidate", "project_unconfirmed"
    if any("minecraft" not in row["requires"] for row in (old, new)):
        return "candidate", "game_rule_missing"
    if any(row["minecraft"] != "match" for row in (old, new)):
        return "candidate", "game_rule_unconfirmed"
    if any("fabricloader" in row["requires"] and row["fabricLoader"] != "match" for row in (old, new)):
        return "candidate", "loader_rule_unconfirmed"
    return "native", "same_project_pinned_files"


def compare_mods(source, target, source_pack=None, target_pack=None):
    original = scan_mods(source, "1.20.1", source_pack)
    proposed = scan_mods(target, "1.21.1", target_pack)
    by_id, projects = defaultdict(set), defaultdict(set)
    for i, row in enumerate(proposed["files"]):
        if row["id"]:
            for mod_id in [row["id"], *row["provides"]]:
                by_id[mod_id].add(i)
        if row["project"]:
            projects[row["project"]].add(i)
    plan = []
    for old in original["files"]:
        indices = sorted(by_id[old["id"]] | projects[old["project"]])
        options = [proposed["files"][i] for i in indices]
        verdict, reason = classify(old, options)
        plan.append({"source": old["file"], "status": verdict, "reason": reason,
                     "targets": [item["file"] for item in options]})
    count = Counter(p["status"] for p in plan)
    notes = []
    for key, group in (("source", original), ("target", proposed)):
        if not group["files"]:
            notes.append(key + "_empty")
        if group["missingFromDirectory"]:
            notes.append(key + "_missing_files")
        if any(row["issue"] or row.get("warnings") for row in group["files"]):
            notes.append(key + "_review_metadata")
    return {"schema": "mcbridge.mods/1", "source": original, "target": proposed, "plan": plan,
            "notes": notes,
            "totals": {key: count[key] for key in ("native", "candidate", "gap", "unknown")},
            "limits": ["local_files_only", "no_nested_resolution", "dependencies_not_solved",
                       "no_runtime_or_migration_guarantee"]}
