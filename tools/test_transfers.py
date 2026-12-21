"""Copy-only recovery must reject positive changes elsewhere, even when totals fall."""
import gzip
import unittest

import test_inventory as fixtures
import test_rescue as worlds
from migration import recovery


def add(chunk, slot, amount, name="minecraft:diamond"):
    stack = {"Slot": worlds.Byte(slot), "id": name}
    if chunk["DataVersion"] == 3465:
        stack["Count"] = worlds.Byte(amount)
    else:
        stack["count"] = amount
    chunk["block_entities"][0]["Items"].append(stack)
    return stack


class Transfers(unittest.TestCase):
    setUp = worlds.Rescue.setUp
    seed = worlds.Rescue.seed
    plan = worlds.Rescue.plan
    apply = worlds.Rescue.apply
    cli = worlds.Rescue.cli

    def test_split_without_net_gain(self):
        def split(old, new):
            add(old, 5, 2)
            add(new, 5, 1)
            add(new, 6, 1)
        self.seed(alter=split)
        with self.assertRaisesRegex(ValueError, "转存.*minecraft:diamond.*槽位 6"):
            self.plan()

    def test_loss_or_unrelated_gain_is_not_a_match(self):
        def other(old, new):
            add(old, 5, 2)
            add(new, 5, 1)
            add(new, 6, 1, "minecraft:emerald")
        self.seed(alter=other)
        plan = self.plan()
        self.assertEqual(plan["plan"]["transferCheck"]["itemTypes"], 1)
        self.apply(plan["pin"])
        self.assertTrue((self.out / "ready").is_dir())

    def test_added_stack_in_another_box(self):
        def box(old, new):
            outer = add(new, 8, 1, "minecraft:shulker_box")
            outer["components"] = {"minecraft:container": [
                {"slot": 11, "item": {"id": "minecraft:diamond", "count": 1}}]}
        self.seed(bag=True, alter=box)
        with self.assertRaisesRegex(ValueError, "转存.*槽位 8 → 11"):
            self.plan()
        self.cli(code=2)
        self.assertFalse(self.out.exists())

    def test_recheck_before_writing_for_both_player_inventories(self):
        pin = self.plan()["pin"]
        for key, label in [("Inventory", "随身"), ("EnderItems", "末影箱")]:
            with self.subTest(field=key):
                actor = dict(UUID=fixtures.PERSON, Inventory=[], EnderItems=[])
                actor[key].append(dict(Slot=4, id="minecraft:diamond", count=1))
                data = dict(DataVersion=3955, WorldGenSettings=dict(seed=fixtures.Long(234)), Player=actor)
                (self.new / "level.dat").write_bytes(gzip.compress(fixtures.root(dict(Data=data))))
                with self.assertRaisesRegex(ValueError, "转存.*" + label) as error:
                    self.apply(pin)
                self.assertNotIn(str(fixtures.PERSON), str(error.exception))
                self.assertFalse(self.out.exists())

    def test_block_all_selections_after_same_slot_increase(self):
        def merge(old, new):
            add(old, 5, 1)
            add(new, 5, 2)
        self.seed(worlds.CASES[:2], alter=merge)
        with self.assertRaisesRegex(ValueError, "转存.*2 个位置.*2 件"):
            self.apply("0"*64)
        self.assertFalse(self.out.exists())

    def test_positive_deltas_only(self):
        from migration.transfers import gains
        def stacks(counts):
            return {(("Inventory", "actor"), (i,), "id"): n for i, n in enumerate(counts) if n}
        for before, after, units, places in [
            ([0, 0, 0], [0, 0, 0], 0, 0),
            ([5, 3, 7], [5, 3, 7], 0, 0),
            ([4, 6, 2], [1, 0, 1], 0, 0),
            ([0, 0, 0], [0, 0, 9], 9, 1),
            ([10, 0, 0], [15, 0, 0], 5, 1),
            ([0, 8, 0], [4, 4, 0], 4, 1),
            ([4, 4, 0], [0, 8, 0], 4, 1),
            ([1, 2, 3, 0], [3, 1, 5, 2], 6, 3),
            ([10, 2, 0], [3, 3, 1], 2, 2),
            ([4294967295, 0], [4294967296, 5], 6, 2),
        ]:
            with self.subTest(before=before, after=after):
                actual = gains(stacks(before), stacks(after))
                self.assertEqual(bool(actual), bool(places))
                if places:
                    self.assertEqual((actual["id"]["count"], actual["id"]["locations"]), (units, places))


if __name__ == "__main__":
    unittest.main()
