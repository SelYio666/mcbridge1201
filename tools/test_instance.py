"""Local-only Fabric instance acceptance tests, using synthetic jars."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile

import desk
from migration import files, instance, mods
from test_inventory import jar, pack


class InstanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.old = self.root / "source/mods"
        self.base = self.root / "target/mods"
        self.extra = self.root / "候选"
        self.job = self.root / "draft"
        self.index = self.root / "new.mrpack"
        self.online = {"rows": []}
        for p in (self.old, self.base, self.extra):
            p.mkdir(parents=True)
        jar(self.base/"base.jar", "base", "1.21.1")
        self.progress = lambda _: None

    def scan(self):
        pack(self.index, self.base, "1.21.1")
        return mods.compare_mods(self.old, self.base, target_pack=self.index)

    def add(self, name, status="release", **kwargs):
        path = self.extra/(name+".jar")
        jar(path, name, "1.21.1", **kwargs)
        self.online["rows"].append(dict(mod=name, status=status, project="proj1234",
                                  candidate={"sha512": hashlib.sha512(path.read_bytes()).hexdigest()}))
        return path

    def audit(self, scan=None):
        return instance.analyze(self.base, scan or self.scan(), self.extra, self.online, self.progress)

    def build(self, report):
        return instance.assemble(report, self.base, self.extra, self.job,
                                 [self.old.parent, self.base.parent, self.extra], self.progress)

    def test_version_boundaries(self):
        for value, expected in [(None, "missing"), ("1.2.0-beta.1", "unknown"), ("1.1.0", "conflict"),
                                ("1.2.0", "match"), ("1.10.0", "match"), ("1.10.0+build.5", "match")]:
            self.assertEqual(instance.requirement(">=1.2.0", value), expected)

    def test_candidates_hash_preview_and_exact_id(self):
        self.add("good")
        self.add("changed").write_bytes(b"wrong")
        self.add("preview", status="preview")
        self.add("renamed")
        self.online["rows"][-1]["mod"] = "new_id"
        result = self.audit()
        self.assertEqual({r["file"]: r["status"] for r in result["checked"]}, {
            "good.jar": "accepted", "preview.jar": "preview",
            "changed.jar": "unverified", "renamed.jar": "identity"})

    def test_alias_and_nested_provider(self):
        nested = BytesIO()
        jar(nested, "lib", "1.21.1", provides=["other"])
        path = self.base/"base.jar"
        jar(path, "base", "1.21.1", jars=[{"file": "included/lib.jar"}])
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("included/lib.jar", nested.getvalue())
        self.add("modx", depends={"minecraft": "1.21.1", "other": ">=1.0"})
        report = self.audit()
        self.assertEqual(report["totals"]["nested"], 1)
        self.assertEqual(report["totals"]["accepted"], 1)

    def test_missing_nested_and_missing_provider_visible(self):
        jar(self.base/"base.jar", "base", "1.21.1", jars=[{"file": "missing.jar"}],
            depends={"lib": "*"})
        report = self.audit()
        self.assertEqual(report["notices"][0]["status"], "nested")
        self.assertEqual(report["totals"]["missing"], 1)

    def test_reject_in_rounds_and_detect_reverse_breaks(self):
        jar(self.base/"base.jar", "base", "1.21.1", breaks={"incompatible": "*"})
        self.add("incompatible")
        self.add("consumer", depends={"minecraft": "1.21.1", "incompatible": "*"})
        report = self.audit()
        self.assertEqual(report["totals"]["accepted"], 0)
        self.assertEqual({i["status"] for i in report["blocked"]}, {"missing", "breaks"})

    def test_no_pack_or_bad_pack_blocks_creation(self):
        no_pack = mods.compare_mods(self.old, self.base)
        with self.assertRaises(files.Refused):
            self.build(self.audit(no_pack))
        self.scan()
        jar(self.base/"base.jar", "changed", "1.21.1")
        scan = mods.compare_mods(self.old, self.base, target_pack=self.index)
        self.assertFalse(self.audit(scan)["canBuild"])

    def test_changed_and_added_inputs_never_published(self):
        scan = self.scan()
        report = self.audit(scan)
        (self.base/"base.jar").write_bytes(b"damaged")
        with self.assertRaises(files.Refused):
            self.audit(scan)
        with self.assertRaises(files.Refused):
            self.build(report)
        self.assertFalse((self.job/"instance").exists())

    def test_candidate_changed_after_analysis(self):
        path = self.add("extra")
        report = self.audit()
        path.write_bytes(b"changed")
        with self.assertRaises(files.Refused):
            self.build(report)
        self.assertFalse((self.job/"instance").exists())

    def test_copies_only_planned_bytes_and_refuses_overwrite(self):
        self.add("verified")
        self.add("unknown").write_bytes(b"invalid")
        (self.base.parent/"options.txt").write_text("private")
        report = self.audit()
        inputs = [files.inventory(p) for p in (self.old, self.extra, self.base)]
        receipt = self.build(report)
        root = Path(receipt["path"])
        self.assertEqual([files.inventory(p) for p in (self.old, self.extra, self.base)], inputs)
        self.assertEqual({p.name for p in (root/".minecraft/mods").iterdir()}, {"base.jar", "verified.jar"})
        self.assertFalse((root/".minecraft/options.txt").exists())
        self.assertEqual(files.read_json(self.job/"audit.json"), report)
        self.assertEqual(files.read_json(root/"mmc-pack.json")["components"][1]["version"], "0.16.10")
        with self.assertRaises(files.Refused):
            self.build(report)
        self.job = self.old.parent/"oops"
        with self.assertRaises(files.Refused):
            self.build(report)

    def test_markup_is_escaped(self):
        report = self.audit()
        report["notices"].append(dict(status="absent", file="<script>bad.jar"))
        self.assertNotIn("<script>", instance.render(report))

    def test_desktop_requires_current_analysis_and_consent(self):
        self.scan()
        app = desk.Desk()
        def task(action, **args):
            app.handle(action, args)
            for _ in range(300):
                state = app.handle("state", {})
                if state["phase"] != "busy":
                    return state
                time.sleep(.01)
            self.fail("timeout")
        plan = task("prepare", mode="check", source=str(self.old), target=str(self.base),
                    targetPack=str(self.index))["plan"]
        result = task("run", ticket=plan["ticket"], mods=True, worlds=False)
        path = result["links"]["mods.json"]
        first = task("audit", report=path)["links"]["audit.json"]
        current = task("audit", report=path)["links"]["audit.json"]
        for stale, confirm in [(first, True), (current, False)]:
            with self.assertRaises(files.Refused):
                task("assemble", report=stale, confirm=confirm, output=str(self.root))
        result = task("assemble", report=current, confirm=True, output=str(self.root))
        self.assertEqual(result["result"]["draft"]["count"], 1)
        self.assertIn(path, app.documents)
        with self.assertRaises(files.Refused):
            task("assemble", report=current, confirm=True, output=str(self.root))


if __name__ == "__main__":
    unittest.main(verbosity=2)
