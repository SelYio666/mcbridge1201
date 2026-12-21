"""Cross-version furnace observations are distinct from gameplay guarantees."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from migration import desktop, difference, electric, files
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
