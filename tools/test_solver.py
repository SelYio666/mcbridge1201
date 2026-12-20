"""Offline tests for Fabric metadata verification. No network, JDK or game needed."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import desk
from migration import files, solver


def line(key, *values):
    return "\t".join([key] + [base64.b64encode(v.encode()).decode() for v in values])


def sample():
    return "\n".join(["counts\t2\t6\t0\t0", line("chosen", "java", "21", ""),
                      line("chosen", "minecraft", "1.21.1", ""),
                      line("chosen", "fabricloader", "0.16.10", ""),
                      line("chosen", "sodium", "0.6.9", "indium"),
                      line("chosen", "loadsupport", "1.1", ""),
                      line("unused", "indium", "1.0.35"), "resolved"])


class SolverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.loader = self.home / "loader.jar"
        self.loader.write_bytes(b"fixture")
        self.jdk = self.home / "test-jdk"
        for file in ("bin/java.exe", "bin/java", "jmods/jdk.compiler.jmod"):
            path = self.jdk / file
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        self.mods = self.home / ".minecraft/mods"
        self.mods.mkdir(parents=True)
        for n in ("a.jar", "b.jar"):
            (self.mods / n).write_bytes(b"abc")
        self.audit = {"loader": solver.LOADER, "files": [
            {"file": n, "sha512": hashlib.sha512(b"abc").hexdigest()} for n in ("a.jar", "b.jar")]}
        self.draft = dict(count=2, path=str(self.home), digest=files.fingerprint(self.audit))

    def test_alias_and_unselected_root_not_deletion(self):
        report = solver.parse(sample(), 2)
        self.assertEqual(report["aliases"]["indium"], ["sodium"])
        self.assertNotIn("indium", report["selected"])
        self.assertIn("未被选中", solver.render(report))
        self.assertIn("minMemory", solver.render(report))

    def test_wrong_version_partial_or_truncated(self):
        with self.assertRaises(files.Refused):
            solver.parse(sample(), 1)
        with self.assertRaises(files.Refused):
            solver.parse(sample().removesuffix("resolved"), 2)
        with self.assertRaises(files.Refused):
            solver.parse(sample().replace(line("chosen", "java", "21", ""),
                                          line("chosen", "java", "17", "")), 2)
        self.assertEqual(solver.parse(sample().replace("\t6\t0\t0", "\t6\t0\t1"), 2)["status"], "partial")

    def test_rejected_diagnostics_are_escaped(self):
        rep = solver.parse("counts\t1\t3\t0\t0\n" + line("blocked", "<script>bad"), 1)
        self.assertEqual(rep["status"], "blocked")
        self.assertNotIn("<script>", solver.render(rep))

    def verify(self):
        return solver.verify(self.draft, self.audit, self.jdk, self.loader, lambda _: None)

    @patch.object(solver.subprocess, "run")
    def test_pinned_loader_required(self, run):
        with self.assertRaises(files.Refused):
            self.verify()
        run.assert_not_called()

    @patch.object(solver, "SHA", hashlib.sha256(b"fixture").hexdigest())
    @patch.object(solver.subprocess, "run")
    def test_added_or_changed_file_prevents_java_start(self, run):
        (self.mods/"a.jar").write_bytes(b"changed")
        with self.assertRaises(files.Refused):
            self.verify()
        (self.mods/"extra.jar").touch()
        with self.assertRaises(files.Refused):
            self.verify()
        run.assert_not_called()

    @patch.object(solver, "SHA", hashlib.sha256(b"fixture").hexdigest())
    @patch.object(solver.subprocess, "run")
    def test_temp_copy_and_classpath(self, run):
        def fake(cmd, **kwargs):
            work = kwargs["cwd"]
            self.assertEqual(cmd[cmd.index("-cp")+1], solver.NAME)
            self.assertNotIn("JAVA_TOOL_OPTIONS", kwargs["env"])
            self.assertNotIn("CLASSPATH", kwargs["env"])
            self.assertEqual((work/"metadata/a.jar").read_bytes(), b"abc")
            self.assertFalse((work/"metadata/a.jar").samefile(self.mods/"a.jar"))
            (work/"selection.tsv").write_text(sample(), "utf8")
            return subprocess.CompletedProcess(cmd, 0)
        run.side_effect = fake
        report = self.verify()
        self.assertEqual(report["status"], "resolved")
        self.assertFalse(run.call_args.kwargs["cwd"].exists())

    @patch.object(solver, "SHA", hashlib.sha256(b"fixture").hexdigest())
    @patch.object(solver.subprocess, "run", side_effect=subprocess.TimeoutExpired("java", 120))
    def test_timeout_not_success(self, run):
        with self.assertRaises(files.Refused):
            self.verify()

    def test_current_draft_and_explicit_consent_required(self):
        app = desk.Desk()
        app.inputs = {"source": {"path": str(self.home)}, "target": {"path": str(self.home), "mods": ".minecraft/mods"}}
        app.documents = {"/report": json.dumps(self.audit)}
        app.state = {"phase": "done", "result": {"draft": self.draft}, "links": {"audit.json": "/report"}}
        for path, ok in (("/old", True), ("/report", False)):
            with self.assertRaises(files.Refused):
                app.handle("solve", dict(report=path, confirm=ok))
        with patch.object(solver, "verify", return_value=solver.parse(sample(), 2)):
            app.handle("solve", dict(report="/report", confirm=True, jdk=str(self.jdk), loader=str(self.loader)))
            for _ in range(200):
                if app.handle("state", {})["phase"] == "done":
                    break
                time.sleep(.01)
        self.assertEqual(app.state["result"]["resolution"]["status"], "resolved")
        self.assertIn("resolution.html", app.state["links"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
