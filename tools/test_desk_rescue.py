"""End-to-end desktop recovery jobs against synthetic local worlds."""
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import desk
from migration import desktop, files
from test_rescue import Byte, Rescue as WorldFixture

# Reuse the typed region fixtures without inheriting the CLI tests.
make_worlds, seed_worlds = WorldFixture.setUp, WorldFixture.seed
del WorldFixture


class DesktopRescue(unittest.TestCase):
    seed = seed_worlds

    def setUp(self):
        make_worlds(self)
        self.session = desk.Desk()

    def job(self, action, **data):
        self.assertEqual(self.session.handle(action, data)["phase"], "busy")
        for _ in range(600):
            state = self.session.handle("state", {})
            if state["phase"] != "busy":
                self.assertIn(state["phase"], ("done", "review"), state)
                return state
            time.sleep(.01)
        self.fail("desktop job timeout")

    def check(self, local=True, backup=False, markers=None):
        plan = self.job("prepare", mode="check", source=str(self.old), target=str(self.new),
                        backup=backup, output=str(self.base))["plan"]
        done = self.job("run", ticket=plan["ticket"], worlds=True, source=".", target=".",
                        local=local, markers=markers or [])
        self.assertFalse(done["result"]["errors"], done)
        self.report = done["links"]["world.json"]
        return done["result"]

    def preview(self, output=None):
        done = self.job("preview-rescue", report=self.report, indexes=[0], output=str(output or self.base))
        return done["result"]["rescue"]

    def apply(self, ticket):
        return self.job("apply-rescue", report=self.report, ticket=ticket, confirm=True)

    def test_recheck_keeps_original_links_and_uses_snapshot(self):
        self.seed(bag=True)
        result = self.check(backup=True)
        self.assertTrue(result["rescue"]["choices"][0]["legacy"])
        original = self.session.documents[self.report]
        (self.old / "other.bin").write_bytes(b"not the baseline")
        before = [files.inventory(p) for p in (self.old, self.new)]
        preview = self.preview()["preview"]
        self.assertFalse(Path(preview["workspace"]).exists())
        done = self.apply(preview["ticket"])
        receipt = done["result"]["rescue"]["copy"]
        self.assertEqual(receipt["aligned"], 1)
        self.assertEqual(receipt["legacy"], 0)
        self.assertEqual(files.fingerprint(files.inventory(Path(receipt["ready"]))[0]), receipt["fingerprint"])
        self.assertEqual(self.session.documents[self.report], original)
        diff = json.loads(self.session.documents[done["links"]["rechecked.json"]])
        self.assertEqual(diff["inner"]["aligned"], 1)
        self.assertIn(done["links"]["rechecked.html"], self.session.documents)
        self.assertEqual(before, [files.inventory(p) for p in (self.old, self.new)])
        with self.assertRaises(files.Refused):
            self.apply(preview["ticket"])
        self.check(local=False)
        self.assertNotIn(done["links"]["rechecked.json"], self.session.documents)

    def test_no_redacted_or_placeholder_actions(self):
        for result in (self.check(markers=["minecraft:shulker_box"]), self.check(local=False)):
            self.assertNotIn("rescue", result)
        with self.assertRaises(files.Refused):
            self.preview()

    def test_stale_ticket_selection_and_consent(self):
        self.check()
        previous = self.report
        self.check()
        for report, indexes in [(previous, [0]), (self.report, [True]), (self.report, [0, 0]),
                                (self.report, [-1]), (self.report, [1]), (self.report, [])]:
            with self.assertRaises(files.Refused):
                self.job("preview-rescue", report=report, indexes=indexes, output=str(self.base))
        self.assertIn("error", self.preview(self.new))
        first = self.preview()["preview"]
        second = self.preview()["preview"]
        for extra in [dict(confirm=False), dict(confirm=1), dict(ticket=first["ticket"]),
                      dict(report=previous), dict(output=str(self.old)), dict(indexes=[0])]:
            with self.assertRaises(files.Refused):
                self.job("apply-rescue", **{**dict(ticket=second["ticket"], report=self.report,
                                                  confirm=True), **extra})
        self.assertFalse(Path(second["workspace"]).exists())
        self.assertFalse(Path(first["workspace"]).exists())

    def test_changed_slot_before_preview(self):
        self.check()
        def change(a, b):
            a["block_entities"][0]["Items"][0]["tag"]["BlockEntityTag"]["Items"][0]["id"] = "minecraft:coal"
        self.seed(alter=change)
        self.assertIn("体检后发生变化", self.preview()["error"])

    def test_transfer_blocks_preview_and_invalidates_previous_ticket(self):
        self.check()
        first = self.preview()["preview"]
        self.assertEqual(first["transferCheck"]["scope"], "readable_slots")
        def moved(old, new):
            new["block_entities"][0]["Items"].append(dict(Slot=Byte(5), id="minecraft:diamond", count=1))
        self.seed(alter=moved)
        view = self.preview()
        self.assertIn("疑似转存", view["error"])
        self.assertNotIn("preview", view)
        with self.assertRaises(files.Refused):
            self.apply(first["ticket"])
        self.assertFalse(Path(first["workspace"]).exists())

    def test_changed_tree_after_preview(self):
        self.check()
        preview = self.preview()["preview"]
        (self.new / "other.bin").write_bytes(b"new content")
        done = self.apply(preview["ticket"])
        self.assertIn("变更", done["result"]["rescue"]["error"])
        self.assertFalse(Path(preview["workspace"]).exists())
        with self.assertRaises(files.Refused):
            self.apply(preview["ticket"])

    def test_copy_survives_failed_recheck_without_false_success(self):
        self.check()
        preview = self.preview()["preview"]
        with patch.object(desktop, "compare", side_effect=OSError("test")):
            done = self.apply(preview["ticket"])
        result = done["result"]["rescue"]["copy"]
        self.assertTrue(Path(result["ready"]).is_dir())
        self.assertIn("未完成", result["error"])
        self.assertNotIn("aligned", result)
        self.assertNotIn("rechecked.json", done["links"])


if __name__ == "__main__":
    unittest.main()
