"""Extended Drawers recovery. Synthetic typed worlds have no launcher dependencies."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from migration import desktop, desk_rescue, files, recovery
import test_inventory as fixtures
import test_rescue as lab
from test_rescue import Byte, Short
from test_inventory import Long

STACKS = [
    (0, "emerald", 256),
    (1, "diamond_pickaxe", 1),
    (2, "gold_ingot", 128),
    (3, "diamond_pickaxe", 1),
]
PICK_TAGS = {
    1: {"Damage": 100,
        "display": {"Name": '{"text":"Diamond Pickaxe A"}'},
        "Enchantments": [{"lvl": Short(2), "id": "minecraft:unbreaking"}]},
    3: {"Damage": 250,
        "display": {"Name": '{"text":"Diamond Pickaxe B"}'},
        "Enchantments": [{"lvl": Short(3), "id": "minecraft:unbreaking"}]},
}


def _slot(version, item_id, amount, tag=None):
    item = {"item": "minecraft:" + item_id}
    if version == 3465 and tag is not None:
        item["tag"] = deepcopy(tag)
    return {
        "amount": Long(amount),
        "voiding": Byte(0),
        "hidden": Byte(0),
        "duping": Byte(0),
        "locked": Byte(0),
        "capacityUpgrade": {"item": "minecraft:air"},
        "limiter": {"item": "minecraft:air"},
        "item": item,
    }


def drawer(version, x=0, z=0):
    return {
        "DataVersion": version,
        "xPos": x // 16,
        "zPos": z // 16,
        "Status": "minecraft:full",
        "sections": [{
            "Y": Byte(4),
            "block_states": {"palette": [{"Name": "extended_drawers:quad_drawer"}]},
        }],
        "block_entities": [{
            "id": "extended_drawers:drawer",
            "x": x,
            "y": 70,
            "z": z,
            "keepPacked": Byte(0),
            "items": [_slot(version, iid, amt, PICK_TAGS.get(i)) for i, iid, amt in STACKS],
        }],
    }


class DrawerTest(unittest.TestCase):
    setUp = lab.Rescue.setUp
    seed = lab.Rescue.seed
    plan = lab.Rescue.plan
    apply = lab.Rescue.apply

    def seed_drawer(self, mutate=None):
        a, b = (drawer(v, -1, -1) for v in (3465, 3955))
        if mutate:
            mutate(a["block_entities"][0], b["block_entities"][0])
        with patch.object(fixtures, "payload", lab.typed):
            for root, chunk in ((self.old, a), (self.new, b)):
                (root / "region/r.-1.-1.mca").write_bytes(fixtures.region([(1023, 2, chunk)]))
        self.slots = [(-1, 70, -1, 1)]

    def test_partial_copy_and_replay(self):
        self.seed_drawer()
        inputs = [files.inventory(w) for w in (self.old, self.new)]
        plan = self.plan()
        self.assertEqual(plan["plan"]["changes"][0]["target"], "drawer")
        self.apply(plan["pin"])
        result = self.out / "ready"
        cells = lab.read(result, lab.CASES[0])["block_entities"][0]["items"]
        self.assertEqual([c["amount"] for c in cells], [256, 1, 128, 1])
        self.assertTrue(all(c.kinds["amount"] == 4 for c in cells))
        self.assertEqual(cells[1]["item"]["components"]["minecraft:damage"], 100)
        self.assertNotIn("components", cells[3]["item"])
        self.assertEqual(inputs, [files.inventory(w) for w in (self.old, self.new)])
        with self.assertRaises(ValueError):
            recovery.recover(self.old, result, self.slots)
        self.assertEqual(len(desk_rescue.candidates(desktop.compare(self.old, result, local=True))), 1)

    def test_desktop_selection_and_independent_counts(self):
        self.seed_drawer()
        diff = desktop.compare(self.old, self.new, local=True)
        self.assertFalse(desk_rescue.candidates(desktop.compare(self.old, self.new)))
        self.assertFalse(desk_rescue.candidates(desktop.compare(
            self.old, self.new, local=True, placeholders=["minecraft:diamond_pickaxe"])))
        session = desk_rescue.Session({"source": {"path": self.old}, "target": {"path": self.new}},
                                      {"source": ".", "target": "."}, {}, diff)
        self.assertEqual([row["slot"][3] for row in session.choices], [1, 3])
        preview = session.plan([0, 1], str(self.base))
        result, docs = session.apply(preview, lambda _: None)
        self.assertEqual(result["drawerAligned"], 2)
        self.assertEqual(result["aligned"], 2)
        self.assertEqual(result["inner"]["aligned"], 0)
        self.assertIn("rechecked.json", docs)

    def test_wrong_host_and_invalid_slot(self):
        self.seed_drawer()
        for i in (0, 2, 4):
            with self.subTest(i=i), self.assertRaises(ValueError):
                recovery.recover(self.old, self.new, [(-1, 70, -1, i)])
        with patch.object(recovery, "block_state", return_value="extended_drawers:single_drawer"):
            with self.assertRaises(ValueError):
                self.plan()

    def test_drawer_refusals(self):
        def put(path, val):
            def m(old, new):
                d = new
                for k in path[:-1]:
                    d = d[k]
                d[path[-1]] = val
            return m
        def drop(old, new):
            new["items"] = new["items"][:3]
        def oldtag(old, new):
            new["items"][1]["item"] = dict(old["items"][1]["item"])
        gs, gu = ["items", 1], ["items", 3]
        cases = [(f, put(gu + [f], Byte(1))) for f in ("locked", "duping", "voiding", "hidden")]
        cases += [
            ("upgrade", put(gu + ["capacityUpgrade"], {"item": "minecraft:diamond"})),
            ("limiter", put(gu + ["limiter"], {"item": "minecraft:hopper"})),
            ("amount-diff", put(gs + ["amount"], Long(2))), ("amount-type", put(gs + ["amount"], 1)),
            ("swap", put(gs + ["item", "item"], "minecraft:netherite_pickaxe")),
            ("components", put(gs + ["item", "components"], {"minecraft:damage": 9})),
            ("unknown-nested", put(gs + ["mystery"], Byte(0))), ("unknown-root", put(["mystery"], Byte(0))),
            ("count", drop), ("repeat-tag", oldtag), ("outer-id", put(["id"], "extended_drawers:compact_drawer")),
        ]
        for name, mutate in cases:
            with self.subTest(case=name):
                self.seed_drawer(mutate)
                with self.assertRaises(ValueError):
                    self.plan()

    def test_recheck_refuses_ambiguous_or_incomplete_rows(self):
        row = dict(group="container", location=dict(dimension="minecraft:overworld", position=[-1, 70, -1],
                   targetBlock="extended_drawers:quad_drawer"), slot=1, status="aligned", flags=[],
                   fromType="extended_drawers:drawer", toType="extended_drawers:drawer")
        selected = {(-1, 70, -1, 1): "drawer"}
        self.assertEqual(desk_rescue.rechecked([row], selected)["drawer"], 1)
        for rows in ([], [row, dict(row, status="changed")], [row, row], [dict(row, flags=["placeholder"])]):
            self.assertEqual(desk_rescue.rechecked(rows, selected)["drawer"], 0)


if __name__ == "__main__":
    unittest.main()
