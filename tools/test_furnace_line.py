"""Disposable Anvil regions with separately indexed block states and vertical conveyors."""
from pathlib import Path
import json
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_inventory as fixtures
from test_compare import make
from test_electric import furnace
from test_inventory import Long
from test_rescue import Byte, typed
from migration import desktop, difference, electric, furnace_line, preflight


class Packed(list):
    pass


def payload(value):
    if isinstance(value, Packed):
        return 12, struct.pack(">i256Q", len(value), *value)
    return typed(value)


def sides():
    def mk(i, j):
        return {"slot": i, "side": j, "config": {"config": 1 if (i, j) == (0, 1) else 2 if (i, j) == (1, 0) else 0}}
    out = {"size": 3}
    for i in range(3):
        out["slot_%d" % i] = {"slotID": i, "output": Byte(0), "input": Byte(0), "filter": Byte(0)}
        for j in range(6):
            out["slot_%d" % i]["side_%d" % j] = mk(i, j)
    return out


def line(modern, counts):
    upper, raw, cooked, lower, barrel = counts
    def stack(i, n, name):
        return dict(Slot=Byte(i), id=name, **({"count": n} if modern else {"Count": Byte(n)}))
    def box(y, n, item):
        b = dict(x=1, y=y, z=0, id="minecraft:barrel", keepPacked=Byte(0),
                 Items=[stack(0, n, item)] if n else [])
        if y != 98:
            b.update(id="minecraft:hopper", TransferCooldown=0)
        return b
    machine = furnace(modern, Long(500), raw)
    if cooked:
        machine["Items"]["Items"].append(stack(1, cooked, "minecraft:glass"))
    machine["slotConfig"] = sides()
    machine["redstoneConfig"] = dict(elements={}) if modern else dict(item_io=0, power_io=0)
    blocks = [box(101, upper, "minecraft:sand"), machine,
              box(99, lower, "minecraft:glass"), box(98, barrel, "minecraft:glass")]
    props = [dict(facing="down", enabled="true"), dict(active="true", facing="north"),
             dict(facing="down", enabled="true"), dict(open="false", facing="north")]
    states = [dict(Name=b["id"], Properties=p) for b, p in zip(blocks, props)]
    return blocks, states


class LineTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.old, self.new, self.mods = [base / n for n in ("old", "new", "mods")]
        self.mods.mkdir()
        fixtures.jar(self.mods / "machine.jar", "techreborn", "1.21.1")

    def write(self, modern, counts, edit=None):
        blocks, states = line(modern, counts)
        words = Packed([0] * 256)
        for i in range(4):
            words[(101-i-96)*16] = (i+1) << 4
        if edit:
            edit(blocks, states)
        version = 3955 if modern else 3465
        chunk = dict(DataVersion=version, xPos=0, zPos=0, block_entities=blocks,
                     sections=[dict(Y=Byte(6), block_states=dict(palette=[dict(Name="minecraft:air")] + states,
                                                               data=words))])
        with patch.object(fixtures, "payload", payload):
            make(self.new if modern else self.old, version, chunk)

    def test_five_readings_and_balance(self):
        for old, new, delta in [
            ((64, 0, 0, 0, 0), (0, 16, 32, 16, 0), 0),
            ((64, 0, 0, 64, 0), (32, 0, 32, 64, 0), 0),
            ((0, 0, 64, 0, 0), (0, 0, 16, 0, 0), -48),
            ((16, 16, 16, 16, 0), (0, 0, 0, 32, 32), 0),
            ((0, 0, 0, 0, 0), (0, 0, 0, 0, 0), 0),
            ((8, 0, 8, 0, 0), (32, 0, 8, 0, 0), 24),
            ((64, 64, 0, 0, 64), (0, 0, 64, 64, 64), 0),
            ((0, 0, 0, 0, 0), (0, 0, 0, 0, 64), 64),
            ((0, 3, 0, 0, 1), (0, 0, 0, 0, 2), -2),
        ]:
            with self.subTest(old=old, new=new):
                self.write(False, old)
                self.write(True, new)
                report = desktop.compare(self.old, self.new)
                row, = report["electricFurnaces"]["rows"]
                flow = row["line"]
                self.assertEqual(flow["delta"], delta)
                for label, vector in (("before", old), ("after", new)):
                    self.assertEqual(tuple(flow[label][f] for f in furnace_line.FIELDS), vector)
                self.assertIn(f"折算变化 {delta:+d} 件", difference.html(report))
                self.assertNotIn("minecraft:glass", json.dumps(report) + difference.html(report))

    def test_unverified_geometry_or_contents_never_balance(self):
        edits = [lambda b, s, i=i, k=k, v=v: s[i]["Properties"].update({k: v}) for i, k, v in [
            (0, "facing", "east"), (2, "facing", "west"), (0, "enabled", "false"),
            (2, "enabled", "false"), (1, "active", "invalid"), (3, "open", "true")]]
        edits.extend([
            lambda b, s: b.pop(3), lambda b, s: b.pop(2), lambda b, s: b.pop(0),
            lambda b, s: b.append(b[2]), lambda b, s: b[3].update(LootTable="demo:test"),
            lambda b, s: b[2].update(TransferCooldown=5),
            lambda b, s: b[0]["Items"][0].update(id="minecraft:dirt"),
            lambda b, s: b[1]["slotConfig"]["slot_1"]["side_0"]["config"].update(config=1),
            lambda b, s: b[1]["slotConfig"]["slot_0"]["side_1"]["config"].update(config=0),
            lambda b, s: b[1]["Upgrades"]["Items"].append({}),
            lambda b, s: s[2].update(Name="minecraft:air"),
            lambda b, s: s[3].pop("Properties"), lambda b, s: b[3].update(z=1),
        ])
        counts = (1, 1, 1, 1, 1)
        self.write(False, counts)
        for i, edit in enumerate(edits):
            with self.subTest(case=i):
                self.write(True, counts, edit)
                report = desktop.compare(self.old, self.new)
                self.assertEqual(report["furnaceLines"]["unverified"], 1)
                self.assertIsNone(report["electricFurnaces"]["rows"][0]["line"]["delta"])
                self.assertIn("不计算差值", difference.html(report))

    def test_unconfigured_empty_machine_with_upstream_material(self):
        self.write(False, (4, 0, 0, 0, 0), lambda b, s:
                   b[1]["slotConfig"]["slot_0"]["side_1"]["config"].update(config=0))
        private = preflight.scan(self.old, self.mods, local=True)
        report = preflight.redact(private)
        self.assertEqual(report, preflight.scan(self.old, self.mods))
        self.assertEqual(report["furnaces"]["empty"], 1)
        self.assertEqual(report["furnaceLines"], dict(observed=1, upperLoaded=1, lowerLoaded=0, unverified=1))
        self.assertIn("暂停升级，先检查电炉附近的漏斗", preflight.html(report))
        machine, = private["locations"]
        self.assertEqual(machine["priority"], "first")
        self.assertEqual(machine["furnace"]["line"]["upper"], 4)
        self.assertNotIn("minecraft:overworld", preflight.html(report))
        self.assertIn("4 / 0 / 0 / 0 / 0", preflight.html(private))

    def test_moved_or_placeholder_line_has_no_delta(self):
        self.write(False, (0, 0, 0, 2, 0))
        self.assertEqual(preflight.scan(self.old, self.mods)["furnaceLines"]["lowerLoaded"], 1)
        self.write(True, (0, 0, 0, 0, 2))
        for marker in ("minecraft:hopper", "minecraft:glass", electric.ID):
            d = desktop.compare(self.old, self.new, placeholders=[marker])
            self.assertFalse(d["furnaceLines"]["same"])
        folder = self.new / "DIM-1"
        folder.mkdir()
        (self.new / "region").rename(folder / "region")
        d = desktop.compare(self.old, self.new)
        self.assertEqual(d["furnaceLines"]["unverified"], 2)


if __name__ == "__main__":
    unittest.main()
