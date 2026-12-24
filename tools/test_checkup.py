"""Public checkup CLI regressions. No launcher, game or real player files needed."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
P0 = ROOT / "runs/p0-fabric-target/plan.json"


def run(*args, ok=True):
    result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/checkup.py"), *map(str, args)],
                            capture_output=True, encoding="utf-8")
    if ok != (result.returncode == 0):
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout if ok else result.stderr


def read_report(*args):
    return json.loads(run(*args, "--format", "json"))


class Checkup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def test_historical_p0_does_not_trust_the_old_summary(self):
        raw = P0.read_bytes()
        report = read_report("--plan", P0)
        plan = report["static"]
        self.assertEqual(plan["summary"], {
            "artifacts": 10, "cleanStatic": 0, "blockedStatic": 5, "wrongLoader": 5,
            "needsDependency": 0, "needsNamespaceIndex": 0, "unknown": 0,
        })
        self.assertEqual(plan["reportedCleanStatic"], 5)
        self.assertNotIn("clientJar", str(report))
        self.assertEqual(P0.read_bytes(), raw)


    def test_incomplete_conflicting_and_future_rows_never_inflate_clean_count(self):
        plan = json.loads(P0.read_bytes())
        base = dict(file="sample.jar", sha256="2"*64, stage="ANALYZED", verdict="clean_static")
        plan["artifacts"] = [
            base, None, {}, dict(base, verdict=None), dict(base, verdict="new_result"),
            dict(base, verdict=["clean_static"]), dict(base, sha256=None),
            dict(base, verdict="wrong_loader", counts={"unmappedNamespaceRefs": 3}),
            dict(base, verdict="needs_namespace_index"), dict(base, verdict="needs_dependency"),
            dict(base, counts={"missingClass": 1}), dict(base, stage="PENDING"),
        ]
        path = self.temp / "mixed.json"
        path.write_text(json.dumps(plan), "utf-8")
        rows = read_report("--plan", path)["static"]
        self.assertEqual(rows["summary"], dict(artifacts=12, cleanStatic=1, blockedStatic=0,
                         wrongLoader=1, needsNamespaceIndex=1, needsDependency=1, unknown=8))
        self.assertEqual(rows["rows"][7]["category"], "wrongLoader")


    def instance(self, name, folders, global_folders=()):
        root = self.temp / name
        version = root / "versions" / name
        version.mkdir(parents=True)
        (version / (name + ".json")).write_text("metadata not needed", "utf-8")
        for parent, names in [(root, global_folders), (version, folders)]:
            for d in names:
                (parent / d).mkdir()
        return root, version

    def test_directory_candidates_do_not_depend_on_version_names_or_a_manifest(self):
        both = ("mods", "saves")
        for name, local, shared, expected in [
            ("fabric-loader-0.16", (), both, "global"),
            ("海上基地 v2", both, (), "local"),
            ("1.20.1", both, both, "conflict"),
            ("私服", ("mods",), ("saves",), "unknown"),
        ]:
            with self.subTest(name=name):
                root, version = self.instance(name, local, shared)
                before = list(root.rglob("*"))
                data = read_report("--root", root)
                self.assertEqual(len(data["instances"]), 1)
                info = data["instances"][0]
                self.assertEqual((info["name"], info["status"]), (name, expected))
                self.assertEqual([x["directory"] for x in info["candidates"]],
                                 [".", "versions/" + name])
                self.assertNotIn(str(self.temp), str(data))
                self.assertEqual(before, list(root.rglob("*")))


    def test_junction_or_symlink_in_one_candidate_blocks_the_whole_pair(self):
        root, folder = self.instance("共享仓库", ("mods",), ("saves", "mods"))
        outside = self.temp / "outside"
        outside.mkdir()
        link = folder / "saves"
        if sys.platform == "win32":
            # The command receives only these two temporary test paths.
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                           check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        item = read_report("--root", root)["instances"][0]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["candidates"][1]["saves"], "blocked")
        self.assertIn("链接", run("--root", link, ok=False))
        # The error names the linked layer and its target, even below it.
        message = run("--root", link / "inner", ok=False)
        self.assertIn(str(link), message)
        self.assertIn(outside.name, message)

    def test_empty_or_multiple_version_roots_do_not_select_an_instance(self):
        self.assertEqual(read_report("--root", self.temp)["instances"][0]["status"], "unknown")
        for name in ("b", "a"):
            for sub in ("saves", "mods"):
                (self.temp / "versions" / name / sub).mkdir(parents=True)
        report = read_report("--root", self.temp)
        self.assertEqual([i["name"] for i in report["instances"]], ["a", "b"])
        self.assertEqual(report["directoryStatus"], "conflict")
        self.assertNotIn("selected", report)


    def test_demo_recomputes_slot_differences_from_v07_readings(self):
        report = read_report("--demo")
        self.assertEqual(report["schema"], "mcbridge.checkup/1")
        self.assertEqual(report["mode"], "demo")
        cases = {c["id"]: c for c in report["checks"]}
        self.assertEqual(cases["vanilla"]["status"], "matched")
        self.assertEqual(cases["iron1"]["status"], "changed")
        self.assertIn("5 → 1", cases["iron1"]["detail"])
        self.assertIn("minecraft:air", cases["missing1"]["detail"])
        self.assertEqual(cases["drawer-direct"]["status"], "changed")
        self.assertIn("386 → 386", cases["drawer-direct"]["detail"])
        for term in ["North", "South", "813", "415", "附魔"]:
            self.assertIn(term, cases["drawer-direct"]["detail"])
        self.assertEqual(cases["drawer-fixed"]["status"], "matched")
        self.assertEqual(cases["drawer-fixed"]["coverage"], {"full": 529, "oldFull": 480})
        self.assertEqual(report["conclusion"], "stop")
        self.assertNotIn("instances", report)


    def test_second_batch_does_not_erase_the_first_gap_or_count_pending_stock_as_lost(self):
        cases = {c["id"]: c for c in read_report("--demo")["checks"]}
        self.assertEqual(cases["machine-drained"]["status"], "matched")
        self.assertIn("4 → 8", cases["machine-drained"]["detail"])
        self.assertEqual(cases["machine-direct"]["status"], "changed")
        self.assertIn("2 → 6", cases["machine-direct"]["detail"])
        self.assertIn("首批少 2", cases["machine-direct"]["detail"])
        for name in ["inlock", "outlock", "starved"]:
            self.assertEqual(cases["machine-" + name]["status"], "pending")

    def test_no_baseline_no_confirmation_and_no_assumed_zero(self):
        fixture = json.loads((ROOT / "fixtures/checkup/observations.json").read_bytes())
        case = next(c for c in fixture["cases"] if c["id"] == "machine-direct")
        fixture["cases"] = [case]
        path = self.temp / "one.json"
        for expected in [None, False, "4", -1]:
            case["expected"] = expected
            path.write_text(json.dumps(fixture), "utf-8")
            report = read_report("--readings", path)
            self.assertEqual(report["conclusion"], "unknown")
            self.assertEqual(report["checks"][0]["status"], "unknown")


    def test_cli_html_and_json_agree_and_replay_byte_for_byte(self):
        from html import unescape
        import re
        for inputs in [("--demo",), ("--plan", P0, "--root", self.temp)]:
            text = run(*inputs)
            page = run(*inputs, "--format", "html")
            data = read_report(*inputs)
            self.assertEqual(text, run(*inputs))
            self.assertEqual(page, run(*inputs, "--format", "html"))
            embedded = re.search(r'<script id="record" type="application/json">(.*?)</script>', page, re.S)
            self.assertIsNotNone(embedded)
            self.assertEqual(json.loads(embedded.group(1)), data)
            visible = [unescape(t) for t in re.findall(r'<span class="line">([^<]*)</span>', page)]
            self.assertEqual([x for x in text.splitlines() if x], visible)
            self.assertIn("静态正常 0", text)
            self.assertIn("加载器不匹配 5", text)
            self.assertIn("缺命名空间索引 0", text)
            self.assertIn(data["sources"]["plan"], text)
            for item in data.get("checks", []):
                self.assertIn(item["detail"].splitlines()[0], text)

    def test_html_does_not_execute_file_names_and_demo_cannot_mix_with_user_inputs(self):
        plan = json.loads(P0.read_bytes())
        plan["artifacts"][0]["file"] = "<img src=x onerror=alert(1)>.jar"
        path = self.temp / "unsafe.json"
        path.write_text(json.dumps(plan), "utf-8")
        page = run("--plan", path, "--format", "html")
        self.assertNotIn("<img", page)
        self.assertIn("&lt;img", page)
        self.assertIn("不能", run("--demo", "--root", self.temp, ok=False))


    def test_unversioned_and_ambiguous_json_are_not_trusted(self):
        path = self.temp / "ambiguous.json"
        for raw in ['{"schemaVersion":"later","artifacts":[]}',
                    '{"schemaVersion":"0.1-draft","artifacts":[],"artifacts":[null]}',
                    '{"schemaVersion":"0.1-draft","artifacts":[NaN]}']:
            path.write_text(raw, "utf-8")
            self.assertNotIn("Traceback", run("--plan", path, ok=False))
        self.assertNotIn("Traceback", run("--plan", self.temp, ok=False))

    def test_missing_fingerprints_and_placeholders_do_not_prove_preservation(self):
        fixture = json.loads((ROOT / "fixtures/checkup/observations.json").read_bytes())
        case = fixture["cases"][0]
        path = self.temp / "incomplete.json"
        for change in ({"targetRegion": None}, {"coverage": {}}, {"placeholder": True},
                       {"position": [1, 2, False]}):
            fixture["cases"] = [{**case, **change}]
            path.write_text(json.dumps(fixture), "utf-8")
            result = read_report("--readings", path)
            self.assertEqual(result["checks"][0]["status"], "unknown")
            self.assertEqual(result["conclusion"], "unknown")

    def test_incomplete_inventory_cannot_be_used_as_a_clean_baseline(self):
        path = self.temp / "gap.json"
        path.write_text(json.dumps({"schemaVersion": "0.1-draft",
                                   "summary": {"artifacts": 2, "cleanStatic": 2},
                                   "artifacts": [{"file": "x.jar", "stage": "ANALYZED",
                                                  "sha256": "b"*64, "verdict": "clean_static"}]}), "utf-8")
        self.assertIn("缺少记录", run("--plan", path))

    def write_plan_and_upgrades(self, upgrades_target=None):
        base = dict(stage="ANALYZED", counts={})
        plan = {"schemaVersion": "0.1-draft", "summary": {"artifacts": 4, "cleanStatic": 1},
                "target": {"minecraft": "1.21.1", "loader": "fabric"},
                "artifacts": [dict(base, file="a.jar", sha256="a"*64, verdict="blocked_static"),
                              dict(base, file="b.jar", sha256="b"*64, verdict="blocked_static"),
                              dict(base, file="c.jar", sha256="c"*64, verdict="clean_static"),
                              dict(base, file="d.jar", sha256="d"*64, verdict="wrong_loader")]}
        upgrades = {"schema": "mcbridge.upgrades/1", "fetchedAt": "2026-12-25T00:00:00Z",
                    "target": upgrades_target or {"minecraft": "1.21.1", "loader": "fabric"},
                    "artifacts": [{"file": "a.jar", "sha256": "a"*64, "status": "official", "version": "2.0"},
                                  {"file": "b.jar", "sha256": "b"*64, "status": "none"},
                                  {"file": "c.jar", "sha256": "c"*64, "status": "unlisted"}]}
        p, u = self.temp / "plan.json", self.temp / "upgrades.json"
        p.write_text(json.dumps(plan), "utf-8")
        u.write_text(json.dumps(upgrades), "utf-8")
        return p, u

    def test_official_versions_split_blocked_mods_into_replace_and_migrate(self):
        plan, upgrades = self.write_plan_and_upgrades()
        static = read_report("--plan", plan, "--upgrades", upgrades)["static"]
        self.assertEqual(static["upgrades"]["summary"],
                         {"replace": 1, "migrate": 1, "try": 1, "unchecked": 1})
        self.assertEqual([r["action"] for r in static["rows"]], ["replace", "migrate", "try", "unchecked"])
        self.assertEqual(static["upgrades"]["blockingLeft"], 2)
        self.assertIn("换官方新版 2.0", run("--plan", plan, "--upgrades", upgrades))

    def test_upgrades_for_another_target_or_without_plan_are_refused(self):
        plan, upgrades = self.write_plan_and_upgrades({"minecraft": "1.21.4", "loader": "fabric"})
        self.assertIn("不一致", run("--plan", plan, "--upgrades", upgrades, ok=False))

    def test_upgrades_alone_need_no_static_plan_and_stay_unconfirmed(self):
        _, upgrades = self.write_plan_and_upgrades()
        report = read_report("--upgrades", upgrades)
        only = report["upgradesOnly"]
        self.assertEqual(only["summary"], {"artifacts": 3, "replace": 1, "check": 2})
        self.assertEqual(report["conclusion"], "unknown")
        self.assertNotIn("static", report)
        text = run("--upgrades", upgrades)
        self.assertIn("没有官方新版", text)
        self.assertIn("换官方新版 2.0", text)

    def test_pack_comparison_marks_dropped_mods_and_lists_additions(self):
        plan, upgrades = self.write_plan_and_upgrades()
        data = json.loads(upgrades.read_text("utf-8"))
        data["artifacts"][0]["inPack"] = False
        data["artifacts"][1]["inPack"] = True
        data["pack"] = {"slug": "demo-pack", "version": "2.0",
                        "added": [{"project": "x", "title": "Cubes Without Borders"}]}
        upgrades.write_text(json.dumps(data), "utf-8")
        static = read_report("--plan", plan, "--upgrades", upgrades)["static"]
        self.assertEqual(static["upgrades"]["pack"]["dropped"], 1)
        self.assertEqual([r.get("inPack") for r in static["rows"]], [False, True, None, None])
        text = run("--plan", plan, "--upgrades", upgrades)
        self.assertIn("整合包新版已去掉", text)
        self.assertIn("新增 · Cubes Without Borders", text)

    def test_attach_pack_needs_no_network_beyond_the_opener(self):
        sys.path.insert(0, str(ROOT / "tools"))
        from checkup_upgrades import attach_pack

        class Reply:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return self.body

        rows = [{"file": "a.jar", "project": "A"}, {"file": "b.jar", "project": "B"}, {"file": "c.jar"}]
        pack = {"slug": "p", "version": "1", "projects": {"A", "N"}}
        opener = lambda req, timeout: Reply(json.dumps([{"id": "N", "title": "New Mod"}]).encode())
        info = attach_pack(rows, pack, opener)
        self.assertEqual([r.get("inPack") for r in rows], [True, False, None])
        self.assertEqual(info["added"], [{"project": "N", "title": "New Mod"}])

    def test_lookup_classification_needs_no_network(self):
        sys.path.insert(0, str(ROOT / "tools"))
        from checkup_upgrades import classify
        jars = [("a.jar", "a"*64, "A"), ("b.jar", "b"*64, "B"), ("c.jar", "c"*64, "C"), ("d.jar", "d"*64, "D")]
        known = {"A": {"id": "v1", "project_id": "p"}, "B": {"id": "v2", "project_id": "q"},
                 "D": {"id": "v4", "project_id": "s"}}
        updates = {"A": {"id": "v9", "version_number": "9.0"}, "D": {"id": "v4", "version_number": "4.0"}}
        rows = {r["file"]: r for r in classify(jars, known, updates)}
        self.assertEqual(rows["a.jar"]["status"], "official")
        self.assertFalse(rows["a.jar"]["current"])
        self.assertEqual(rows["b.jar"]["status"], "none")
        self.assertEqual(rows["c.jar"]["status"], "unlisted")
        self.assertTrue(rows["d.jar"]["current"])


if __name__ == "__main__":
    unittest.main()
