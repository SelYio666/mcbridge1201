"""Exercise the offline snapshot CLI on disposable trees. No game files or network required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from migration import files, snapshot as snap

TOOLS = Path(__file__).resolve().parent

# End the child without cleanup after one published file and one partial write.
CRASH = """
import os, sys
from migration import snapshot as snap
real = snap.transfer
count = 0
def interrupt(path, stream):
    global count
    count += 1
    if count == 2:
        stream.write(b'partial')
        stream.flush()
        os._exit(73)
    return real(path, stream)
snap.transfer = interrupt
snap.materialize(sys.argv[1], sys.argv[2], restore=sys.argv[3] == 'restore')
"""


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.src = self.root / "整合包 A"
        self.job = self.root / "copies"
        self.dst = self.root / "recovery"
        (self.src / "saves/世界/region").mkdir(parents=True)
        (self.src / "saves/世界/空目录").mkdir()
        (self.src / "config").mkdir()
        (self.src / "config/options.json").write_bytes(b'{"ok":true}')
        (self.src / "saves/世界/session.lock").write_bytes(b"abc")
        (self.src / "saves/世界/region/r.0.0.mca").write_bytes(bytes(range(256)))
        (self.src / "launch.bat").write_bytes(b"never executed")
        (self.src / "empty").touch()
        self.before = files.inventory(self.src)
        self.expected = files.fingerprint(self.before[0])

    def cli(self, *args, refused=False):
        p = subprocess.run([sys.executable, "-B", TOOLS / "snapshot.py", *args],
                           capture_output=True, cwd=TOOLS, timeout=25)
        self.assertEqual(p.returncode, 2 if refused else 0, p.stderr.decode("utf-8", "replace"))
        self.assertFalse(p.stdout if refused else p.stderr)
        result = json.loads(p.stderr if refused else p.stdout)
        if refused:
            self.assertEqual(result["state"], "refused")
        return result

    def crash(self, restore=False):
        source, dest = (self.job, self.dst) if restore else (self.src, self.job)
        p = subprocess.run([sys.executable, "-B", "-c", CRASH, source, dest,
                            "restore" if restore else "create"],
                           capture_output=True, cwd=TOOLS, timeout=25)
        self.assertEqual(p.returncode, 73, p.stderr)
        self.assertFalse((dest / "ready").exists())
        self.assertEqual(len(list(dest.glob(".copy-*.part"))), 1)
        self.cli("verify", dest, refused=True)

    def test_plan_is_read_only_and_create_pins_digest(self):
        plan = self.cli("plan", self.src, self.job)
        self.assertEqual(plan["treeSha256"], self.expected)
        self.assertEqual(plan["space"]["copies"], 3)
        self.assertGreaterEqual(plan["space"]["estimatedBytes"], 3 * plan["bytes"])
        self.assertGreaterEqual(plan["space"]["extraRestoreBytes"], plan["bytes"])
        self.assertGreaterEqual(plan["space"]["peakBytesWithRestore"], 4 * plan["bytes"])
        self.cli("create", self.src, self.job, "--expect-sha256", "0"*64, refused=True)
        self.assertFalse(self.job.exists())
        self.assertEqual(files.inventory(self.src), self.before)

    def test_independent_copies_and_third_directory_restore(self):
        pin = ["--expect-sha256", self.expected]
        made = self.cli("create", self.src, self.job, *pin)
        self.assertEqual(made["state"], "ready")
        self.assertEqual(set(made["copies"]), {"snapshot", "baseline", "trial"})
        paths = [self.src, *(Path(p) for p in made["copies"].values())]
        for p in paths:
            self.assertEqual(files.inventory(p)[0], self.before[0])
        for key in self.before[0]["files"]:
            self.assertEqual(len({os.stat(p / key).st_ino for p in paths}), 4)
            self.assertFalse((Path(made["copies"]["snapshot"]) / key).stat().st_mode & 0o222)
        for name in ("baseline", "trial"):
            (Path(made["copies"][name]) / "config/options.json").write_bytes(b"")
        self.assertTrue(self.cli("verify", self.job, "--check-source", self.src, *pin)["sourceUnchanged"])
        result = self.cli("restore", self.job, self.dst, *pin)
        self.assertNotIn("sourceUnchanged", result)
        self.assertTrue(result["snapshotUnchanged"])
        restored = Path(result["copies"]["instance"])
        self.assertEqual(restored, self.dst / "ready/instance")
        self.assertEqual(self.cli("verify", self.dst, *pin)["treeSha256"], self.expected)
        (restored / "empty").write_bytes(b"write after launch")
        self.cli("verify", self.dst, refused=True)
        self.assertEqual(self.cli("verify", self.job)["treeSha256"], self.expected)
        self.assertEqual(files.inventory(self.src), self.before)

    def test_real_process_exit_resumes_create_and_restore(self):
        self.crash()
        self.cli("restore", self.job, self.dst, refused=True)
        self.assertFalse(self.dst.exists())
        self.assertEqual(self.cli("create", self.src, self.job, "--resume")["reusedFiles"], 1)
        self.assertFalse((self.job / "ready/snapshot/config/options.json").stat().st_mode & 0o222)
        self.crash(restore=True)
        result = self.cli("restore", self.job, self.dst, "--resume")
        self.assertEqual(result["reusedFiles"], 1)
        self.assertEqual(result["treeSha256"], self.expected)
        self.assertEqual(files.inventory(self.dst / "ready/instance")[0], self.before[0])
        self.assertEqual(files.inventory(self.src), self.before)

    def test_resume_requires_matching_journal_source_and_stage(self):
        self.crash()
        with files.reader(self.job / "job.json", exclusive=True):
            self.cli("create", self.src, self.job, "--resume", refused=True)
        (self.src / "empty").write_bytes(b"source changed")
        self.cli("create", self.src, self.job, "--resume", refused=True)
        (self.src / "empty").write_bytes(b"")
        partial = self.job / ".building/snapshot/config/options.json"
        partial.write_bytes(b"damaged")
        self.cli("create", self.src, self.job, "--resume", refused=True)
        self.assertEqual(partial.read_bytes(), b"damaged")
        self.assertFalse((self.job / "ready").exists())

    def test_crash_before_publish_does_not_commit_manifest(self):
        rename = os.rename
        def interrupted(src, dst):
            if Path(dst).name == "ready":
                raise OSError("interrupted")
            rename(src, dst)
        with patch("os.rename", interrupted), self.assertRaises(OSError):
            snap.materialize(self.src, self.job)
        self.assertTrue((self.job / ".building/snapshot.json").exists())
        self.cli("verify", self.job, refused=True)
        result = snap.materialize(self.src, self.job, resume=True)
        self.assertEqual(result["reusedFiles"], 3 * len(self.before[0]["files"]))

    def test_mutation_after_last_copy_prevents_publish(self):
        real = snap.copy_tree
        def changing(*args):
            real(*args)
            if args[2].name == "trial":
                (self.src / "empty").write_bytes(b"new progress")
        with patch.object(snap, "copy_tree", changing), self.assertRaises(files.Refused):
            snap.materialize(self.src, self.job)
        self.assertFalse((self.job / "ready").exists())
        self.assertEqual((self.src / "empty").read_bytes(), b"new progress")

    def test_corruption_in_trial_before_publish_is_detected(self):
        real = snap.copy_tree
        def damage(*args):
            real(*args)
            if args[2].name == "trial":
                (args[2] / "config/options.json").write_bytes(b"")
        with patch.object(snap, "copy_tree", damage), self.assertRaises(files.Refused):
            snap.materialize(self.src, self.job)
        self.assertFalse((self.job / "ready").exists())
        self.assertEqual(files.inventory(self.src), self.before)

    def test_empty_source_and_missing_journal_cannot_pass(self):
        empty = self.root / "wrong-instance"
        empty.mkdir()
        self.cli("create", empty, self.job, refused=True)
        self.assertFalse(self.job.exists())
        self.job.mkdir()
        self.cli("create", self.src, self.job, "--resume", refused=True)
        self.assertFalse(list(self.job.iterdir()))

    def test_matching_metadata_cannot_override_external_digest(self):
        other = self.root / "other"
        other.mkdir()
        (other / "different").write_bytes(b"different")
        snap.materialize(other, self.job)
        self.cli("restore", self.job, self.dst, "--expect-sha256", self.expected, refused=True)
        self.assertFalse(self.dst.exists())

    def test_out_of_space_before_creation_and_during_write(self):
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            self.assertGreater(snap.plan(self.src, self.job)["space"]["missingBytes"], 0)
            with self.assertRaises(files.Refused):
                snap.materialize(self.src, self.job)
        self.assertFalse(self.job.exists())
        with patch.object(snap, "transfer", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
            snap.materialize(self.src, self.job)
        self.assertFalse((self.job / "ready").exists())
        self.assertEqual(files.inventory(self.src), self.before)

    def test_corrupt_or_injected_snapshot_cannot_restore(self):
        snap.materialize(self.src, self.job)
        payload = self.job / "ready/snapshot"
        manifest = self.job / "ready/snapshot.json"
        original = manifest.read_bytes()
        manifest.write_bytes(original.replace(b'"size":0', b'"size":false', 1))
        self.cli("restore", self.job, self.dst, refused=True)
        manifest.write_bytes(original)
        (payload / "extra").touch()
        self.cli("restore", self.job, self.dst, refused=True)
        (payload / "extra").unlink()
        (payload / "config/options.json").chmod(0o600)
        (payload / "config/options.json").write_bytes(b'{"ok":null}')
        self.cli("restore", self.job, self.dst, refused=True)
        self.assertFalse(self.dst.exists())
        self.assertEqual(files.inventory(self.src), self.before)

    def test_restore_survives_changed_or_missing_origin(self):
        snap.materialize(self.src, self.job)
        (self.src / "empty").write_bytes(b"new progress")
        self.cli("verify", self.job, "--check-source", self.src, refused=True)
        self.cli("restore", self.job, self.src / "danger", refused=True)
        self.src.rename(self.root / "moved")
        self.cli("restore", self.job, self.src, refused=True)
        self.assertFalse(self.src.exists())
        snap.materialize(self.job, self.dst, restore=True, expect=self.expected)
        self.assertEqual(files.inventory(self.dst / "ready/instance")[0], self.before[0])

    def test_nested_existing_and_completed_targets_are_protected(self):
        for dest in (self.src, self.src / "child", self.root, self.root / "absent/new"):
            with self.subTest(dest=dest), self.assertRaises((OSError, files.Refused)):
                snap.materialize(self.src, dest)
        snap.materialize(self.src, self.job)
        self.cli("restore", self.job, self.job / "child", refused=True)
        self.cli("create", self.src, self.job, "--resume", refused=True)
        self.assertEqual(files.inventory(self.src), self.before)

    def test_locked_world_is_refused_before_writes(self):
        with files.reader(self.src / "saves/世界/session.lock"):
            self.cli("create", self.src, self.job, refused=True)
        self.assertFalse(self.job.exists())

    def test_hard_links_are_refused(self):
        os.link(self.src / "empty", self.root / "outside")
        with self.assertRaises(files.Refused):
            snap.materialize(self.src, self.job)
        self.assertFalse(self.job.exists())

    def test_junction_or_symlink_at_parent_and_inside_source(self):
        link = self.src / "link"
        outside = self.root / "other"
        outside.mkdir()
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link, outside],
                           check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(files.Refused):
            snap.materialize(self.src, self.job)
        with self.assertRaises(files.Refused):
            snap.materialize(self.src / "config", link / "new")
        self.assertFalse(self.job.exists())
        self.assertFalse((outside / "new").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
