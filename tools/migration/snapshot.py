"""Create, resume and verify a directory transaction without running any copied code."""
import os
from pathlib import Path
import shutil
import stat

from .files import (Refused, canonical, directory, destination, fingerprint,
                    inspect, inventory, new_file, read_json, reader, require_new, save,
                    sync_dir, transfer)

VERSION = "mcbridge.snapshot/1"
COPIES = ("snapshot", "baseline", "trial")
RESTORED = ("instance",)


def summary(tree):
    return {"files": len(tree["files"]), "directories": len(tree["directories"]),
            "bytes": sum(e["size"] for e in tree["files"].values()), "treeSha256": fingerprint(tree)}


def space(destination_parent, tree, copies, reused=0):
    # Estimate cluster rounding and directory entries; the current .part becomes the
    # corresponding final file by rename, not a second full-size temporary copy.
    unit = 4096
    if hasattr(os, "statvfs"):
        unit = max(unit, os.statvfs(destination_parent).f_frsize)
    allocated = sum((row["size"] + unit - 1) // unit * unit for row in tree["files"].values())
    metadata = (len(tree["directories"]) + len(tree["files"]) + 8) * unit
    per_copy = allocated + metadata
    overhead = len(canonical(tree)) + 16 * unit
    needed = max(0, copies * per_copy + overhead - reused)
    free = shutil.disk_usage(destination_parent).free
    extra = per_copy + overhead if copies > 1 else 0
    return {"freeBytes": free, "estimatedBytes": needed, "missingBytes": max(0, needed - free),
            "copies": copies, "extraRestoreBytes": extra, "peakBytesWithRestore": needed + extra,
            "missingWithRestoreBytes": max(0, needed + extra - free)}


def request(source, target, operation):
    source = directory(source)
    target = destination(target, [source])
    if source.parent == source:
        raise Refused("请选择具体实例或世界目录")
    if operation == "restore":
        checked = verify(source)
        original = Path(checked["original"])
        target = destination(target, [original])
        if checked["operation"] != "create":
            raise Refused("请从原始快照恢复")
        return source / "ready" / "snapshot", target, original, checked["treeSha256"]
    return source, target, source, None


def source_inventory(source):
    tree, stamps = inventory(source)
    if not tree["files"]:
        raise Refused("没有可备份的文件，请核对实例目录")
    return tree, stamps


def plan(source, target):
    source, target, _, _ = request(source, target, "create")
    require_new(target)
    tree, _ = source_inventory(source)
    return {"state": "plan", "source": str(source), "workspace": str(target),
            **summary(tree), "space": space(target.parent, tree, len(COPIES))}


def prepare_folder(path):
    if os.path.lexists(path):
        if not stat.S_ISDIR(inspect(path).st_mode) or path.is_mount():
            raise Refused(f"工作目录异常 {path}")
    else:
        path.mkdir(mode=0o700)


def validate_stage(stage, tree, names):
    """Never use paths from a journal to open files. Reinspect actual partial trees."""
    existing = {name: set() for name in names}
    reused = 0
    if not os.path.lexists(stage):
        return existing, reused
    prepare_folder(stage)
    if any(p.name not in (*names, "snapshot.json") for p in stage.iterdir()):
        raise Refused("中断目录存在未登记内容")
    for name in names:
        folder = stage / name
        if not os.path.lexists(folder):
            continue
        prepare_folder(folder)
        partial, _ = inventory(folder)
        if set(partial["directories"]) - set(tree["directories"]):
            raise Refused("中断目录出现未知子目录")
        for key, item in partial["files"].items():
            if tree["files"].get(key) != item:
                raise Refused(f"中断件校验失败 {name}/{key}")
            existing[name].add(key)
            reused += item["size"]
    return existing, reused


def copy_tree(source, workspace, target, tree, existing):
    prepare_folder(target)
    for rel in tree["directories"]:
        prepare_folder(target / rel)
    for key, expected in tree["files"].items():
        if key in existing:
            continue
        original, copy = source / key, target / key
        attr = inspect(original)
        with new_file(workspace, copy) as tmp:
            if transfer(original, tmp) != expected:
                raise Refused(f"复制时来源发生变化 {key}")
        os.utime(copy, ns=(attr.st_atime_ns, attr.st_mtime_ns))
        if os.name != "nt":
            os.chmod(copy, 0o600 | (attr.st_mode & 0o100))


def protect_snapshot(folder, tree):
    # Best effort against an accidental in-place edit, not an access-control boundary.
    # Include previously completed files when resuming an interrupted operation.
    for rel in tree["files"]:
        path = folder / rel
        info = inspect(path)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(f"快照文件类型异常 {rel}")
        if info.st_mode & 0o222:
            os.chmod(path, stat.S_IRUSR)
        if inspect(path).st_mode & 0o222:
            raise Refused(f"无法设置快照只读属性 {rel}")


def materialize(source, target, *, restore=False, resume=False, expect=None):
    operation = "restore" if restore else "create"
    names = RESTORED if restore else COPIES
    source, workspace, original, expected = request(source, target, operation)
    stage, ready = workspace / ".building", workspace / "ready"
    if resume:
        directory(workspace)
        require_new(ready)
    else:
        require_new(workspace)
    tree, start = source_inventory(source)
    digest = fingerprint(tree)
    if (expected is not None and expected != digest) or (expect is not None and expect != digest):
        raise Refused("来源与指定的 SHA-256 不符")
    job = {"schema": VERSION, "operation": operation, "workspace": str(workspace),
           "source": str(source), "original": str(original), "treeSha256": digest}
    if not resume:
        check_space(workspace.parent, tree, names, 0)
        workspace.mkdir(mode=0o700)
        sync_dir(workspace.parent)
        save(workspace, workspace / "job.json", job)

    # No work is accepted until the final directory rename. Concurrent attempts
    # take a non-blocking lock and must match the original request byte for byte.
    with reader(workspace / "job.json", exclusive=True) as journal:
        if journal.read() != canonical(job):
            raise Refused("中断记录不匹配，来源、位置或任务已经变化")
        require_new(ready)
        existing, reused = validate_stage(stage, tree, names)
        capacity = check_space(workspace, tree, names, reused)
        prepare_folder(stage)
        for name in names:
            copy_tree(source, workspace, stage / name, tree, existing[name])
        if not restore:
            protect_snapshot(stage / "snapshot", tree)
        for name in names:
            if inventory(stage / name)[0] != tree:
                raise Refused(f"副本未通过校验 {name}")
        if inventory(source) != (tree, start):
            raise Refused("提交前来源已变化，保留中断件")
        if directory(workspace) != workspace or directory(stage) != stage:
            raise Refused("工作路径已变化")
        manifest = {"job": job, "tree": tree}
        marker = stage / "snapshot.json"
        if not os.path.lexists(marker):
            save(workspace, marker, manifest)
        if canonical(read_json(marker)) != canonical(manifest):
            raise Refused("提交前清单校验失败")
        sync_dir(stage)
        require_new(ready)
        os.rename(stage, ready)
        sync_dir(workspace)
    checked = "snapshotUnchanged" if restore else "sourceUnchanged"
    return {**job, **summary(tree), "state": "ready", checked: True,
            "reusedFiles": sum(map(len, existing.values())), "space": capacity,
            "copies": {name: str(ready / name) for name in names}}


def check_space(parent, tree, names, reused):
    capacity = space(parent, tree, len(names), reused)
    if capacity["missingBytes"]:
        raise Refused(f"可用空间不足，估计还需 {capacity['missingBytes']} 字节")
    return capacity


def verify(value, *, check_source=None, expect=None):
    workspace = directory(value)
    if not os.path.lexists(workspace / "ready"):
        raise Refused("任务未提交，无法用于恢复")
    ready = directory(workspace / "ready")
    if ready.is_mount():
        raise Refused("不接受嵌套挂载点")
    job = read_json(workspace / "job.json")
    manifest = read_json(ready / "snapshot.json")
    if (job.get("schema") != VERSION or job.get("workspace") != str(workspace)
            or job.get("operation") not in ("create", "restore")
            or not all(isinstance(job.get(k), str) and Path(job[k]).is_absolute()
                       and ".." not in Path(job[k]).parts and not Path(job[k]).drive.startswith("\\")
                       for k in ("source", "original"))
            or job["operation"] == "create" and job["source"] != job["original"]
            or canonical(manifest.get("job")) != canonical(job)):
        raise Refused("快照身份不匹配")
    # A modified trial or baseline must not prevent recovery from the independent snapshot.
    name = "snapshot" if job["operation"] == "create" else "instance"
    payload = directory(ready / name)
    if payload.is_mount():
        raise Refused("不接受嵌套挂载点")
    tree, _ = inventory(payload)
    digest = fingerprint(tree)
    if (job.get("treeSha256") != digest or canonical(manifest.get("tree")) != canonical(tree)
            or expect is not None and expect != digest):
        raise Refused("快照指纹或清单校验失败")
    result = {**job, **summary(tree), "state": "verified", "verifiedCopy": str(payload)}
    if check_source is not None:
        origin = directory(check_source)
        if str(origin) != job["original"] or inventory(origin)[0] != tree:
            raise Refused("原始目录与快照不一致")
        result["sourceUnchanged"] = True
    return result
