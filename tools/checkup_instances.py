"""Directory-only discovery for the offline checkup, separate from launchable versions."""
import stat
from pathlib import Path


def entry_type(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "blocked"
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "blocked"
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    return "file" if stat.S_ISREG(info.st_mode) else "blocked"


def candidate(root, path):
    return {"directory": path.relative_to(root).as_posix(),
            "mods": entry_type(path / "mods"), "saves": entry_type(path / "saves")}


def describe(name, choices, blocked=False):
    keys = ("mods", "saves")
    usable = [c for c in choices if all(c[k] == "directory" for k in keys)]
    if blocked or any(c[k] == "blocked" for c in choices for k in keys):
        status = "blocked"
    elif len(usable) > 1:
        status = "conflict"
    elif not usable:
        status = "unknown"
    else:
        status = "global" if usable[0]["directory"] == "." else "local"
    return {"name": name, "status": status, "candidates": choices}


def directory_status(instances):
    if any(item["status"] == "blocked" for item in instances):
        return "blocked"
    if len(instances) != 1:
        return "conflict" if instances else "unknown"
    return instances[0]["status"]


def plain_path(value: Path, kind: str):
    path = value.absolute()
    if (".." in path.parts or any(entry_type(p) != "directory" for p in reversed(path.parents))
            or entry_type(path) != kind):
        raise ValueError("输入不可用、类型错误或包含链接，需指定不含 .. 的普通路径")
    return path


def discover(root: Path):
    """List potential data roots. Never read a version profile or descend into mods/saves."""
    root = plain_path(root, "directory")
    shared = candidate(root, root)
    versions = root / "versions"
    kind = entry_type(versions)
    if kind == "absent":
        return [describe(".", [shared])]
    if kind != "directory":
        return [describe("versions", [shared], blocked=True)]
    result = []
    for folder in sorted(versions.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        kind = entry_type(folder)
        if kind == "file":
            continue
        if kind != "directory":
            result.append(describe(folder.name, [shared], blocked=True))
            continue
        metadata = entry_type(folder / (folder.name + ".json"))
        local = candidate(root, folder)
        if metadata == "absent" and local["mods"] == local["saves"] == "absent":
            continue
        result.append(describe(folder.name, [shared, local], metadata not in ("file", "absent")))
    return result or [describe(".", [shared])]
