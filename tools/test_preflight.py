"""Run with python -B tools/test_preflight.py. Only disposable data."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from migration import desktop, files, preflight
from test_inventory import chunk, jar, player, stack
from test_compare import make, target


class PreflightTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.world, self.mods = self.root / "私有存档", self.root / "mods"
        self.mods.mkdir()
        self.item = dict(stack(3), id="demo:private_item")
        make(self.world, 3465, chunk(contents=[self.item]))

    def run_scan(self, **kwargs):
        return preflight.scan(self.world, self.mods, **kwargs)

    def test_empty_target_never_claims_safety(self):
        r = self.run_scan()
        self.assertEqual(r["rows"][0]["status"], "absent")
        self.assertEqual(r["totals"]["absent"], 1)
        self.assertTrue(r["incomplete"])
        self.assertIsNone(r["worldRetention"])
        self.assertIn("暂停升级", preflight.html(r))
        self.assertIn("检测覆盖范围限制", preflight.html(r))
        jar(self.mods / "demo.jar", "demo", "1.21.1")
        clean_page = preflight.html(self.run_scan())
        self.assertIn("在已读范围内未发现缺失同名 ID 的命名空间", clean_page)
        self.assertIn("检测覆盖范围限制", clean_page)

    def test_exact_id_only_and_version(self):
        for name, attrs, version, expected in [
            ("demo_gear", {}, "1.21.1", "absent"), ("gear_demo", {}, "1.21.1", "absent"),
            ("demo", {}, "1.21.1", "direct"), ("other", {"provides": ["demo"]}, "1.21.1", "alias"),
            ("demo", {}, "1.20.1", "review"), ("demo", {"environment": "server"}, "1.21.1", "absent")]:
            with self.subTest(name=name, attrs=attrs):
                jar(self.mods / "A.jar", name, version, **attrs)
                self.assertEqual(self.run_scan()["rows"][0]["status"], expected)

    def test_nested_and_unreadable_targets(self):
        jar(self.root / "child.jar", "demo", "1.21.1")
        jar(self.mods / "main.jar", "outer", "1.21.1", jars=[{"file": "child.jar"}])
        with zipfile.ZipFile(self.mods / "main.jar", "a") as z:
            z.write(self.root / "child.jar", "child.jar")
        (self.mods / "broken.jar").write_bytes(b"invalid")
        r = self.run_scan()
        self.assertTrue(r["incomplete"])
        self.assertEqual(r["rows"][0]["status"], "nested")
        self.assertEqual(r["target"]["unreadable"], 1)

    def test_model_container_and_item_counts_are_separate(self):
        data = chunk(contents=[self.item, dict(stack(1, 1), id="minecraft:shulker_box")])
        data["block_entities"][0]["id"] = "more_chests:iron_chest"
        actor = player(4)
        actor["Inventory"] = [self.item]
        actor["EnderItems"] = [self.item]
        make(self.world, 3465, data, Player=actor)
        r = self.run_scan()
        rows = {row["namespace"]: row for row in r["rows"]}
        self.assertEqual(set(rows), {"demo", "more_chests"})
        self.assertEqual(rows["more_chests"]["containers"], 1)
        self.assertEqual(rows["more_chests"]["heldStacks"], 2)
        self.assertEqual(rows["demo"]["stacks"], 3)
        self.assertEqual(rows["demo"]["units"], 9)
        self.assertEqual(r["blindStacks"], 1)

    def test_opaque_machine_not_empty_inventory(self):
        data = chunk()
        data["block_entities"][0]["id"] = "mystery:reactor"
        make(self.world, 3465, data)
        row, = self.run_scan()["rows"]
        self.assertEqual((row["opaque"], row["containers"]), (1, 0))

    def test_duplicate_and_broken_provider(self):
        jar(self.mods / "1.jar", "demo", "1.21.1")
        jar(self.mods / "2.jar", "demo", "1.21.1")
        self.assertEqual(self.run_scan()["rows"][0]["status"], "review")
        jar(self.mods / "2.jar", "demo", "1.21.1", jars=[{"file": "absent.jar"}])
        self.assertTrue(self.run_scan()["incomplete"])

    def test_directories_without_target_world_and_cli_parity(self):
        before = files.inventory(self.root)
        plan = desktop.prepare({"mode": "check", "source": str(self.world),
                                "target": str(self.mods)}, lambda _: None)
        self.assertTrue(plan["hasPreflight"])
        self.assertFalse(plan["hasWorlds"] or plan["hasMods"])
        with self.assertRaises(files.Refused):
            desktop.run(plan, {"preflight": True, "source": "../"}, lambda _: None)
        r, docs = desktop.run(plan, {"preflight": True, "source": "."}, lambda _: None)
        self.assertFalse(r["errors"])
        for fmt in ["json", "html"]:
            raw = subprocess.check_output([sys.executable, "-B", Path(__file__).with_name("preflight.py"),
                                           self.world, self.mods, "--format", fmt]).decode("utf8")
            self.assertNotIn("private_item", raw)
            self.assertNotIn("私有存档", raw)
            self.assertNotIn(str(self.root), raw)
            saved = docs["preflight." + fmt]
            if fmt == "json":
                self.assertEqual(json.loads(raw), json.loads(saved))
            else:
                self.assertEqual(raw.strip(), saved.strip())
        self.assertEqual(before, files.inventory(self.root))

    def test_unsupported_source_and_overlap(self):
        with self.assertRaises(files.Refused):
            preflight.scan(self.world, self.root)
        make(self.world, 3955, target())
        with self.assertRaises(files.Refused):
            self.run_scan()

    def test_local_groups_both_risks_once_and_retains_vanilla_contents(self):
        data = chunk(contents=[self.item, stack(8, 4), dict(stack(1, 8), id="minecraft:shulker_box")])
        data["block_entities"][0]["id"] = "more_chests:iron_chest"
        make(self.world, 3465, data)
        result = self.run_scan(local=True)
        one, = result["locations"]
        self.assertEqual((one["dimension"], one["position"]), ("minecraft:overworld", [0, 70, 0]))
        self.assertEqual(one["holderStatus"], "absent")
        self.assertEqual([s["slot"] for s in one["items"]], [0, 4, 8])
        self.assertEqual(one["items"][0]["status"], "absent")
        self.assertIn("换箱", one["items"][0]["action"])
        self.assertIn("原版箱", one["items"][1]["action"])
        self.assertIn("内层", one["items"][2]["action"])
        self.assertEqual(preflight.redact(result), self.run_scan())
        self.assertNotIn("locations", self.run_scan())

    def test_player_sources_are_distinct_and_not_world_coordinates(self):
        actor = player(2)
        actor["Inventory"] = [dict(self.item, Slot=-106)]
        actor["EnderItems"] = [self.item]
        make(self.world, 3465, chunk(contents=[stack()]), Player=actor)
        report = self.run_scan(local=True)
        rows = {r["kind"]: r for r in report["locations"]}
        self.assertEqual(set(rows), {"Inventory", "EnderItems"})
        self.assertEqual(rows["Inventory"]["actor"], rows["EnderItems"]["actor"])
        self.assertNotIn("position", rows["Inventory"])
        self.assertIn("副手", preflight.html(report))
        self.assertNotIn(rows["Inventory"]["actor"], json.dumps(preflight.redact(report)))

    def test_opaque_and_empty_stay_distinct_and_dimension_escaped(self):
        record = chunk(contents=[])
        record["block_entities"][0]["id"] = "more_chests:iron_chest"
        record["block_entities"].append({"id": "mystery:machine", "x": 5, "y": 10, "z": 3})
        make(self.world, 3465, record)
        report = self.run_scan(local=True)
        rows = {x["holder"]: x for x in report["locations"]}
        self.assertIsNone(rows["mystery:machine"]["items"])
        self.assertEqual(rows["more_chests:iron_chest"]["items"], [])
        self.assertEqual(rows["mystery:machine"]["position"], [5, 10, 3])
        self.assertEqual(len(report["locations"]), 2)
        rows["mystery:machine"]["dimension"] = "<script>unsafe</script>"
        self.assertNotIn("<script>", preflight.html(report))
        self.assertIn("&lt;script&gt;", preflight.html(report))

    def test_explicit_opt_in_separates_downloads_and_matches_cli(self):
        plan = desktop.prepare({"mode": "check", "source": str(self.world),
                                "target": str(self.mods)}, lambda _: None)
        data = {"preflight": True, "source": ".", "local": True, "preflightLocal": "true"}
        before = files.inventory(self.root)
        _, docs = desktop.run(plan, data, lambda _: None)
        self.assertEqual(set(docs), {"preflight.html", "preflight.json"})
        r, both = desktop.run(plan, dict(data, preflightLocal=True), lambda _: None)
        self.assertEqual(r["preflight"]["locationCount"], 1)
        self.assertNotIn("private_item", json.dumps(r))
        for fmt in ("json", "html"):
            self.assertEqual(docs["preflight." + fmt], both["preflight." + fmt])
            local = both["preflight-local." + fmt]
            self.assertIn("demo:private_item", local)
            self.assertNotIn("private_item", docs["preflight." + fmt])
            output = subprocess.check_output([sys.executable, "-B", Path(__file__).with_name("preflight.py"),
                                              self.world, self.mods, "--format", fmt, "--local"]).decode("utf8")
            if fmt == "json":
                self.assertEqual(json.loads(output), json.loads(local))
            else:
                self.assertEqual(output.strip(), local.strip())
                self.assertIn("请勿公开", local)
        self.assertEqual(before, files.inventory(self.root))

    def test_same_coordinates_different_dimensions_and_only_relevant_slots(self):
        from test_inventory import region
        record = chunk(contents=[self.item, stack(1, 5)])
        make(self.world, 3465, record)
        nether = self.world / "DIM-1/region"
        nether.mkdir(parents=True)
        (nether / "r.0.0.mca").write_bytes(region([(0, 2, record)]))
        rows = self.run_scan(local=True)["locations"]
        self.assertEqual({r["dimension"] for r in rows}, {"minecraft:overworld", "minecraft:the_nether"})
        self.assertTrue(all(len(r["items"]) == 1 for r in rows))
        self.assertTrue(all(r["items"][0]["slot"] == 0 for r in rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)
