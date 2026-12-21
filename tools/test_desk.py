"""Offline acceptance tests for the GUI service. Uses only disposable synthetic instances."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import desk
from migration import desktop, files
from test_compare import make, pick, target
from test_inventory import chunk, jar, pack


class DeskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.old, self.new, self.out = (self.root / name for name in ("旧 版", "目标", "输出"))
        self.out.mkdir()
        for folder, version in ((self.old, "1.20.1"), (self.new, "1.21.1")):
            mods = folder / "mods"
            mods.mkdir(parents=True)
            jar(mods / "test.jar", "demo", version)
            pack(self.root / (version + ".mrpack"), mods, version)
        self.left = self.old / "saves/世界"
        self.right = self.new / "saves/世界"
        make(self.left, 3465, chunk(contents=[pick()]))
        changed = pick(True)
        del changed["components"]["minecraft:enchantments"]
        make(self.right, 3955, target(changed))
        self.inputs = {"mode": "check", "source": str(self.old), "target": str(self.new),
                       "output": str(self.out)}
        self.pair = {"source": "saves/世界", "target": "saves/世界", "worlds": True, "mods": True}
        self.progress = lambda message: None

    def prepare(self, **updates):
        return desktop.prepare({**self.inputs, **updates}, self.progress)

    def run_plan(self, plan, **updates):
        return desktop.run(plan, {**self.pair, **updates}, self.progress)

    def test_dual_reports_are_read_only_and_escaped(self):
        before = files.inventory(self.root)
        result, docs = self.run_plan(self.prepare())
        self.assertEqual(set(docs), {"world.html", "world.json", "mods.html", "mods.json"})
        self.assertEqual(result["world"]["totals"]["changed"], 1)
        self.assertEqual(result["mods"]["totals"]["candidate"], 1)
        self.assertNotIn("Secret", docs["world.html"])
        self.assertEqual(files.inventory(self.root), before)
        plan = json.loads(docs["mods.json"])
        plan["plan"][0]["source"] = "<script>test</script>"
        self.assertNotIn("<script>", desktop.mod_document(plan))

    def test_manifest_matching_and_missing_files(self):
        plan = self.prepare(sourcePack=str(self.root/"1.20.1.mrpack"),
                            targetPack=str(self.root/"1.21.1.mrpack"))
        result, _ = self.run_plan(plan, worlds=False)
        self.assertEqual(result["mods"]["totals"]["native"], 1)
        (self.new/"mods/test.jar").unlink()
        result, docs = self.run_plan(self.prepare(), worlds=False)
        self.assertEqual(result["mods"]["totals"]["gap"], 1)
        self.assertNotIn("world.html", docs)

    def test_missing_game_declaration_stays_visible_in_both_reports(self):
        folder = self.new / "mods"
        jar(folder / "test.jar", "demo", None, depends={"fabricloader": "*"})
        pack(self.root / "1.21.1.mrpack", folder, "1.21.1")
        plan = self.prepare(sourcePack=str(self.root/"1.20.1.mrpack"),
                            targetPack=str(self.root/"1.21.1.mrpack"))
        result, docs = self.run_plan(plan, worlds=False)
        self.assertEqual(result["mods"]["totals"]["candidate"], 1)
        self.assertEqual(json.loads(docs["mods.json"])["plan"][0]["reason"], "game_rule_missing")
        self.assertIn("至少一端未声明游戏版本", docs["mods.html"])

    def test_direct_world_and_saves_folders(self):
        plan = self.prepare(source=str(self.left), target=str(self.right))
        self.assertEqual(plan["source"]["worlds"], ["."])
        self.assertFalse(plan["hasMods"])
        _, docs = self.run_plan(plan, mods=False, source=".", target=".", local=True)
        self.assertIn("Secret", docs["world.html"])
        plan = self.prepare(source=str(self.left.parent), target=str(self.right.parent))
        self.assertEqual(plan["source"]["worlds"], ["世界"])

    def test_preflight_then_backup_then_restore_to_new_directory(self):
        original = files.inventory(self.old)
        plan = self.prepare(backup=True)
        self.assertFalse(Path(plan["workspace"]).exists())
        self.assertEqual(plan["space"]["copies"], 3)
        result, _ = self.run_plan(plan)
        receipt = result["receipt"]
        self.assertEqual(receipt["treeSha256"], plan["treeSha256"])
        restore = self.prepare(mode="restore", source=receipt["workspace"], pin=receipt["treeSha256"])
        second, _ = desktop.run(restore, {}, self.progress)
        recovered = Path(second["receipt"]["copies"]["instance"])
        self.assertEqual(files.inventory(recovered)[0], original[0])
        self.assertEqual(files.inventory(self.old), original)
        with self.assertRaises(files.Refused):
            self.prepare(mode="restore", source=receipt["workspace"], pin="0"*64)

    def test_refuse_changed_input_and_conflicting_destinations(self):
        for root in (self.old, self.new, self.left):
            with self.assertRaises(files.Refused):
                self.prepare(backup=True, output=str(root))
        plan = self.prepare(backup=True)
        (self.old/"new progress").touch()
        with self.assertRaises(files.Refused):
            self.run_plan(plan)
        self.assertFalse(Path(plan["workspace"]).exists())

    def test_preflight_rejects_unlisted_world_and_invalid_placeholder(self):
        make(self.old/"saves/世界二", 3465, chunk())
        plan = self.prepare(backup=True)
        self.assertEqual(len(plan["source"]["worlds"]), 2)
        for updates in ({"source": ""}, {"target": "../other"}, {"markers": ["not valid"]}):
            with self.assertRaises(files.Refused):
                self.run_plan(plan, **updates)
        self.assertFalse(list(self.out.iterdir()))

    def test_one_failure_does_not_hide_other_results(self):
        (self.right/"level.dat").write_bytes(b"bad")
        result, docs = self.run_plan(self.prepare())
        self.assertIn("mods.html", docs)
        self.assertNotIn("world", result)
        self.assertEqual(len(result["errors"]), 1)

    def test_empty_and_overlapping_roots_rejected(self):
        for value in (self.out, self.old, self.left, Path("relative-dir")):
            with self.assertRaises(files.Refused):
                self.prepare(target=str(value))

    def test_previous_ticket_cannot_start_a_second_job(self):
        session = desk.Desk()
        session.work("prepare", self.inputs, None)
        ticket = session.state["plan"]["ticket"]
        session.work("prepare", self.inputs, None)
        with self.assertRaises(files.Refused):
            session.handle("run", {**self.pair, "ticket": ticket})
        session.progress("working")
        with self.assertRaises(files.Refused):
            session.handle("exit", {})

    def test_loopback_service_and_report_lifecycle(self):
        with desk.server() as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(server.shutdown)
            headers = {"Origin": "http://" + server.authority, "X-MCBridge": server.desk.token,
                       "Content-Type": "application/json"}

            def call(path, data=None, code=200, **extra):
                conn = http.client.HTTPConnection(*server.server_address, timeout=10)
                conn.request("GET" if data is None else "POST", path,
                             None if data is None else json.dumps(data), {**headers, **extra})
                response = conn.getresponse()
                self.assertEqual(response.status, code)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                raw = response.read()
                conn.close()
                return raw if data is None else json.loads(raw)

            def task(action, data):
                call("/api/"+action, data)
                for _ in range(200):
                    result = call("/api/state", {})
                    if result["phase"] != "busy":
                        return result
                    time.sleep(.025)
                self.fail("timeout")

            try:
                self.assertIn(b"MCBridge", call("/"))
                self.assertIn("名称、损耗、附魔", call("/example").decode())
                call("/api/state", {}, 403, Origin="http://example.invalid")
                call("/api/state", {}, 403, **{"X-MCBridge": "absent"})
                call("/", None, 403, Host="example.invalid")
                call("/unknown", None, 404)
                plan = task("prepare", self.inputs)["plan"]
                result = task("run", {**self.pair, "ticket": plan["ticket"]})
                path = result["links"]["world.json"]
                self.assertEqual(json.loads(call(path))["mode"], "redacted")
                task("prepare", self.inputs)
                call(path, None, 404)
            finally:
                server.shutdown()
                worker.join(3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
