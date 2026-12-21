"""Cross-version furnace observations are distinct from gameplay guarantees."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from migration import desktop, difference, electric, files, preflight
import test_inventory as fixtures
from test_compare import make
from test_rescue import Byte, typed
from test_inventory import Long


def furnace(modern, power, amount=3):
    item = dict(Slot=Byte(0), id="minecraft:sand")
    item.update({"count": amount} if modern else {"Count": Byte(amount)})
    cfg = {f"slot_{i}": {"slotID": i} for i in range(3)}
    return dict(id=electric.ID, x=1, y=100, z=0, keepPacked=Byte(0),
                Items={"Items": [item] if amount else []}, Upgrades={"Items": []},
                slotConfig=dict(size=3, **cfg), redstoneConfig={}, PowerAcceptor={"energy": power})


class Electric(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old, self.new = [Path(tmp.name).resolve() / k for k in ("old", "new")]

    def write(self, modern, block, state=electric.ID, version=None):
        chunk = fixtures.chunk()
        data = 3955 if modern else 3465
        chunk.update(DataVersion=version or data, block_entities=[block] if block else [],
                     sections=[dict(Y=Byte(6), block_states=dict(palette=[dict(Name=state)]))])
        with patch.object(fixtures, "payload", typed):
            make(self.new if modern else self.old, data, chunk)

    def compare(self, **kw):
        return desktop.compare(self.old, self.new, **kw)

    def test_preflight_counts_each_furnace_once(self):
        cases = [
            (None, "unknown"),
            ((0, 0, 0), "empty"),
            ((2, 0, 0), "stacked"),
            ((64, 0, 0), "stacked"),
            ((1, 0, 0), "single"),
            ((1, 64, 64), "single"),
            ((1, 1, 0), "single"),
            ((0, 1, 0), "other"),
            ((0, 0, 1), "other"),
            ((0, 64, 0), "other"),
            ((0, 0, 64), "other"),
            ((0, 1, 1), "other"),
            ((3, 2, 1), "stacked"),
        ]
        blocks = []
        for i, (amounts, _) in enumerate(cases):
            block = furnace(False, Long(0), 0)
            block["x"] = i
            if amounts is None:
                block["Upgrades"]["Items"].append({})
            else:
                block["Items"]["Items"] = [dict(Slot=Byte(slot), id="minecraft:sand", Count=Byte(n))
                                           for slot, n in enumerate(amounts) if n]
            blocks.append(block)
        chunk = fixtures.chunk()
        chunk.update(block_entities=blocks, sections=[dict(Y=Byte(6), block_states=dict(
            palette=[dict(Name=electric.ID)]))])
        with patch.object(fixtures, "payload", typed):
            make(self.old, 3465, chunk)
        self.new.mkdir()
        fixtures.jar(self.new / "machine.jar", "techreborn", "1.21.1")
        result = preflight.scan(self.old, self.new, local=True)
        self.assertEqual(result["furnaces"], dict(stacked=3, single=3, other=5, empty=1, unknown=1))
        self.assertEqual(len(result["locations"]), len(cases))
        for record in result["locations"]:
            index = record["position"][0]
            state = cases[index][1]
            self.assertEqual(record["furnace"]["state"], state)
            self.assertEqual(record["furnace"]["energy"], None if state == "unknown" else 0)
            self.assertEqual(record["priority"] == "first", state in ("stacked", "unknown"))

    def test_preflight_with_and_without_matching_mod(self):
        self.write(False, furnace(False, Long(747)))
        self.new = self.new.with_name("mods")
        self.new.mkdir()
        for installed in (False, True):
            if installed:
                fixtures.jar(self.new / "machine.jar", "techreborn", "1.21.1")
            before = files.inventory(self.old)
            plan = desktop.prepare(dict(mode="check", source=str(self.old), target=str(self.new)), lambda _: None)
            summary, docs = desktop.run(plan, dict(preflight=True, source=".", preflightLocal=True), lambda _: None)
            self.assertFalse(summary["errors"])
            local = json.loads(docs["preflight-local.json"])
            redacted = json.loads(docs["preflight.json"])
            self.assertEqual(redacted, preflight.redact(local))
            self.assertEqual(redacted, preflight.scan(self.old, self.new))
            self.assertEqual(redacted["totals"]["direct"], int(installed))
            self.assertEqual(summary["preflight"]["furnaces"]["stacked"], 1)
            self.assertEqual(local["locations"][0]["priority"], "first")
            self.assertIn("停止上料", docs["preflight-local.html"])
            self.assertIn("747", docs["preflight-local.html"])
            self.assertIn("输入槽堆叠", docs["preflight.html"])
            for text in (docs["preflight.json"], docs["preflight.html"]):
                for word in ("747", "minecraft:sand", electric.ID, "minecraft:overworld", "position"):
                    self.assertNotIn(word, text)
            self.assertEqual(files.inventory(self.old), before)

    def test_independent_changes(self):
        for a, b, x, y in [(0, 1000, 3, 3), (747, 547, 3, 0), (147, 147, 0, 0),
                           (1000, 0, 0, 64), (147, 147, 64, 1)]:
            with self.subTest(a=a, b=b, x=x, y=y):
                self.write(False, furnace(False, Long(a), x))
                self.write(True, furnace(True, Long(b), y))
                before = files.inventory(self.new)
                d = self.compare()
                self.assertEqual(files.inventory(self.new), before)
                power, = d["electricFurnaces"]["rows"]
                self.assertEqual(power["delta"], b-a)
                self.assertEqual(power["status"], "changed" if a != b else "same")
                row, = d["rows"]
                self.assertEqual(power["ref"], row["ref"])
                self.assertEqual(row["status"], "aligned" if x == y else "changed" if x else "added")
                self.assertIsNone(d["worldRetention"])

    def test_unknown_layout_does_not_count_as_empty(self):
        self.write(False, furnace(False, Long(747)))
        for change in [
            lambda b: b["PowerAcceptor"].update(energy=747),
            lambda b: b["PowerAcceptor"].update(energy=Long(-1)),
            lambda b: b["PowerAcceptor"].update(energy=Long(1001)),
            lambda b: b["PowerAcceptor"].update(extra=1),
            lambda b: b["Items"]["Items"][0].update(count=Byte(3)),
            lambda b: b["Items"]["Items"][0].update(Slot=Byte(3)),
            lambda b: b["Items"]["Items"][0].update(count=65),
            lambda b: b["Items"]["Items"][0].update(count=0),
            lambda b: b["Items"]["Items"][0].update(components={}),
            lambda b: b["Items"]["Items"].append(b["Items"]["Items"][0]),
            lambda b: b["Upgrades"]["Items"].append({}),
            lambda b: b["slotConfig"]["slot_0"].update(slotID=1),
            lambda b: b.update(keepPacked=Byte(1)),
        ]:
            with self.subTest(change=change):
                block = furnace(True, Long(747))
                change(block)
                self.write(True, block)
                self.assert_unknown()

    def assert_unknown(self, **kw):
        d = self.compare(**kw)
        row, = d["electricFurnaces"]["rows"]
        self.assertIsNone(row["delta"])
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(d["totals"]["aligned"], 0)

    def test_missing_stale_or_wrong_host(self):
        self.write(False, furnace(False, Long(747)))
        self.write(True, None, "minecraft:air")
        self.assert_unknown()
        self.write(True, furnace(True, Long(747)), "techreborn:other")
        self.assert_unknown()
        self.write(True, furnace(False, Long(747)), version=3465)
        self.assert_unknown()
        self.write(True, furnace(True, Long(747)))
        self.assert_unknown(placeholders=[electric.ID])
        self.write(False, furnace(False, Long(747)), "minecraft:air")
        self.assert_unknown()

    def test_redaction_and_html(self):
        self.write(False, furnace(False, Long(747)))
        self.write(True, furnace(True, Long(547)))
        d = self.compare()
        html = difference.html(d)
        self.assertIn("747 → 547", html)
        self.assertIn('href="#G0001-s0"', html)
        self.assertNotIn(electric.ID, json.dumps(d) + html)
        self.assertNotIn("position", d["electricFurnaces"]["rows"][0])
        local = self.compare(local=True)
        self.assertIn("[1, 100, 0]", difference.html(local))
        self.assertEqual(local["electricFurnaces"]["summary"], d["electricFurnaces"]["summary"])


if __name__ == "__main__":
    unittest.main()
