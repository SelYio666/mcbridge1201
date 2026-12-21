"""Ordinary local files only. Never follow or reproduce links, mounts or special files."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

WINDOWS = os.name == "nt"


class Refused(ValueError):
    """The source, working area or observed data did not meet the copy contract."""


def canonical(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def fingerprint(data):
    return hashlib.sha256(canonical(data)).hexdigest()


def inspect(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Refused(f"不接受链接或重解析点 {path}")
    if stat.S_ISREG(info.st_mode):
        if info.st_nlink != 1:
            raise Refused(f"不接受共享硬链接 {path}")
    elif not stat.S_ISDIR(info.st_mode):
        raise Refused(f"不接受特殊文件 {path}")
    return info


def directory(value):
    path = Path(value).absolute()
    if ".." in path.parts or (os.name == "nt" and path.drive.startswith("\\")):
        raise Refused("请使用不含 .. 的普通本地目录")
    for parent in (*reversed(path.parents), path):
        if not stat.S_ISDIR(inspect(parent).st_mode):
            raise Refused(f"需要目录 {parent}")
    return path.resolve(strict=True)


def disjoint(a, b):
    if a.is_relative_to(b) or b.is_relative_to(a):
        raise Refused("目录相同或互相包含，请选择独立目录")


def destination(value, protected):
    path = Path(value)
    if not path.name or path.name == ".." or (os.name == "nt" and (
            path.name[-1] in " ." or ":" in path.name or path.is_reserved())):
        raise Refused("目标需要一个新的普通目录名")
    path = directory(path.parent) / path.name
    # Check physical ancestors too, e.g. a different drive spelling of a source directory.
    for root in protected:
        disjoint(root, path)
        if root.exists() and any(os.path.samefile(root, parent) for parent in path.parents):
            raise Refused("目标目录指向受保护的来源")
    return path


def signature(info):
    # Windows stat(path) may report a creation time in ctime while fstat reports
    # a change time, and only stat(path) infers the executable bit from a suffix.
    mode = info.st_mode
    changed = info.st_ctime_ns
    size = info.st_size
    if WINDOWS:
        mode &= ~0o111
        changed = getattr(info, "st_birthtime_ns", info.st_ctime_ns)
        # Windows directory index sizes can vary without a membership change.
        # Validate names explicitly in check_listing, including case-only renames.
        if stat.S_ISDIR(mode):
            size = None
    return (info.st_dev, info.st_ino, mode, info.st_nlink, size, info.st_mtime_ns, changed)


def check_directory(before, after):
    """Explain refusals without treating any one difference as harmless."""
    if before != after:
        fields = ("卷", "目录标识", "类型或权限", "链接数", "目录大小", "修改时间",
                  "创建时间" if os.name == "nt" else "状态变化时间")
        changes = "、".join(k for k, a, b in zip(fields, before, after) if a != b)
        raise Refused(f"清点期间目录发生变化（{changes}）。请暂停游戏和同步后重新检查。")


def check_listing(folder, before, entries):
    check_directory(before, signature(inspect(folder)))
    if WINDOWS:
        # Compare exact strings: WindowsPath equality folds case.
        if sorted(child.name for child in folder.iterdir()) != [p.name for p in entries]:
            raise Refused("清点期间目录子项发生变化。请暂停游戏和同步后重新检查。")
        check_directory(before, signature(inspect(folder)))


def lock(stream):
    """Hold until close. Java session.lock uses an OS byte-range lock."""
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBRLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.lockf(stream.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB, 1)
    except OSError as exc:
        raise Refused(f"文件占用或无法确认锁状态 {stream.name}") from exc


@contextmanager
def reader(path, *, exclusive=False):
    before = inspect(path)
    if not stat.S_ISREG(before.st_mode):
        raise Refused(f"需要普通文件 {path}")
    # No writes, even for the session.lock probe.
    with path.open("rb") as stream:
        if exclusive or path.name.casefold() == "session.lock":
            lock(stream)
        if signature(before) != signature(os.fstat(stream.fileno())):
            raise Refused(f"打开文件时发生变化 {path}")
        yield stream
        if (signature(before) != signature(os.fstat(stream.fileno()))
                or signature(before) != signature(inspect(path))):
            raise Refused(f"读取时文件发生变化 {path}")


def transfer(source, output=None):
    hasher, size = hashlib.sha256(), 0
    with reader(source) as stream:
        while chunk := stream.read(1024 * 1024):
            hasher.update(chunk)
            size += len(chunk)
            if output is not None:
                output.write(chunk)
        if size != os.fstat(stream.fileno()).st_size:
            raise Refused(f"读数与文件大小不符 {source}")
    return {"size": size, "sha256": hasher.hexdigest()}


def inventory(root):
    """Return a portable content manifest and a local identity map for race checks."""
    tree = {"directories": [], "files": {}}
    stamps = {}
    device = inspect(root).st_dev

    def visit(folder):
        info = inspect(folder)
        if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
            raise Refused(f"目录或卷发生变化 {folder}")
        start = stamps[folder.relative_to(root).as_posix()] = signature(info)
        entries = sorted(folder.iterdir(), key=lambda p: p.name)
        for child in entries:
            meta = inspect(child)
            rel = child.relative_to(root).as_posix()
            if meta.st_dev != device:
                raise Refused(f"不接受嵌套卷 {rel}")
            if stat.S_ISDIR(meta.st_mode):
                if child.is_mount():
                    raise Refused(f"不接受嵌套挂载点 {rel}")
                tree["directories"].append(rel)
                visit(child)
            else:
                stamps[rel] = signature(meta)
                tree["files"][rel] = transfer(child)
        check_listing(folder, start, entries)
        if WINDOWS and entries:
            for child in entries:
                if signature(inspect(child)) != stamps[child.relative_to(root).as_posix()]:
                    raise Refused("清点期间目录子项的标识或属性发生变化。请暂停游戏和同步后重新检查。")
            check_directory(start, signature(inspect(folder)))

    visit(root)
    return tree, stamps


def sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def require_new(path):
    if os.path.lexists(path):
        raise Refused(f"拒绝覆盖已有路径 {path}")


@contextmanager
def new_file(workspace, target):
    """Unfinished bytes never enter a copy. Publish only after close, in the same volume."""
    require_new(target)
    with tempfile.NamedTemporaryFile(mode="wb", dir=workspace, prefix=".copy-", suffix=".part",
                                     delete=False) as stream:
        yield stream
        stream.flush()
        os.fsync(stream.fileno())
    require_new(target)
    os.rename(stream.name, target)
    sync_dir(target.parent)


def save(workspace, target, data):
    with new_file(workspace, target) as stream:
        stream.write(canonical(data))


def read_json(path):
    with reader(path) as stream:
        raw = stream.read()
    data = json.loads(raw)
    if not isinstance(data, dict) or raw != canonical(data):
        raise Refused("清单格式或内容已更改")
    return data
