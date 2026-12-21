"""Directory-size noise must not hide changes to membership or regular files."""
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from migration import files, regions


class DirectoryChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(files, "WINDOWS", True))

    def test_only_directory_size_is_ignored_on_windows(self):
        base = dict(st_dev=1, st_ino=2, st_mode=stat.S_IFDIR | 0o755, st_nlink=2,
                    st_size=0, st_mtime_ns=100, st_ctime_ns=200, st_birthtime_ns=300)
        def sig(**change):
            return files.signature(SimpleNamespace(**{**base, **change}))
        for field, value in dict(st_dev=9, st_ino=9, st_mode=stat.S_IFDIR | 0o555,
                                 st_nlink=3, st_mtime_ns=101, st_birthtime_ns=301).items():
            with self.subTest(field=field):
                self.assertNotEqual(sig(), sig(**{field: value}))
        mode = stat.S_IFREG | 0o644
        self.assertNotEqual(sig(), sig(st_mode=mode))
        self.assertNotEqual(sig(st_mode=mode), sig(st_mode=mode, st_size=4096))
        self.assertEqual(sig(), sig(st_size=4096))
        with patch.object(files, "WINDOWS", False):
            self.assertNotEqual(sig(), sig(st_size=4096))

    def test_size_only_changes_during_and_between_scans(self):
        (self.root / "region").mkdir()
        (self.root / "region" / "a").write_bytes(b"data")
        expected = files.inventory(self.root)
        original = files.inspect
        size = 0
        def noisy(path):
            nonlocal size
            info = original(path)
            if not stat.S_ISDIR(info.st_mode):
                return info
            size += 4096
            attrs = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
            return SimpleNamespace(**{**attrs, "st_size": size})
        with patch.object(files, "inspect", noisy), patch.object(regions, "inspect", noisy):
            self.assertEqual(files.inventory(self.root), expected)
            self.assertEqual(regions.children(self.root), [self.root / "region"])

    def test_second_listing_uses_exact_names(self):
        for before, after, same in [
            (["b 2", "a 1"], ["a 1", "b 2"], True),
            (["报告", "附录"], ["报告", "附录", "插图"], False),
            (["说明", "图片 一", "图片 二"], ["说明", "图片 一"], False),
            (["旧 名", "日志"], ["新 名", "日志"], False),
            (["日志", "配置"], ["日志", "设置"], False),
            (["alpha", "Beta"], ["Alpha", "Beta"], False),
            ([], [], True),
            ([], ["新增 项"], False),
        ]:
            with self.subTest(before=before, after=after):
                entries = [[self.root / name for name in names] for names in (before, after)]
                with patch.object(Path, "iterdir", side_effect=entries):
                    if same:
                        self.assertEqual([p.name for p in regions.children(self.root)], sorted(before))
                    else:
                        with self.assertRaises(files.Refused):
                            regions.children(self.root)

    def test_addition_with_restored_directory_time(self):
        (self.root / "seed").write_bytes(b"original")
        before = self.root.stat()
        transfer = files.transfer
        def add(path):
            result = transfer(path)
            (self.root / "extra").write_bytes(b"late")
            os.utime(self.root, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result
        with patch.object(files, "transfer", add), self.assertRaises(files.Refused):
            files.inventory(self.root)

    def test_same_name_replacement_with_restored_times(self):
        item = self.root / "seed"
        item.write_bytes(b"old")
        before, original = self.root.stat(), item.stat()
        transfer = files.transfer
        def replace(path):
            result = transfer(path)
            other = self.root / "other"
            other.write_bytes(b"new")
            os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
            other.replace(path)
            os.utime(self.root, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result
        with patch.object(files, "transfer", replace), self.assertRaises(files.Refused):
            files.inventory(self.root)


if __name__ == "__main__":
    unittest.main()
