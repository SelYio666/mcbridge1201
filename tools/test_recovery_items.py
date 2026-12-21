"""Recovery matrix for dyed shulkers, host slot bounds and equipment components."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from migration import desktop, desk_rescue, nbt, recovery
from migration.files import Refused
from migration.recovery_items import EQUIPMENT, MATERIALS, restore
import test_inventory as fixtures
import test_rescue as lab

COLORS = "white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black"
ITEMS = "copper_ingot oak_log cobblestone lapis_lazuli amethyst_shard netherite_ingot quartz wheat"


def make_stack(name="diamond_pickaxe", damage=123, enchant="efficiency", level=3):
    return dict(Slot=lab.Byte(7), Count=lab.Byte(1), id="minecraft:" + name, tag=dict(
        Damage=damage, RepairCost=7,
        Enchantments=[dict(id="minecraft:" + enchant, lvl=lab.Short(level))]))


def typed(obj):
    with patch.object(fixtures, "payload", lab.typed):
        return nbt.Decoder(fixtures.root(obj)).root()


def convert(entry):
    left, right = (lab.first(c) for c in lab.pair(lab.CASES[0]))
    left["tag"]["BlockEntityTag"]["Items"] = [entry]
    raw, _ = restore(typed(left), typed(right))
    outer = nbt.Decoder(b"\x0a\0\0" + raw).root()
    return outer["components"]["minecraft:container"][0]["item"]


class Equipment(unittest.TestCase):
    def test_every_supported_equipment_damage_boundary(self):
        self.assertEqual(len(EQUIPMENT), 28)
        for name, (durability, _) in EQUIPMENT.items():
            with self.subTest(name=name):
                entry = make_stack(name.split(":")[1], durability - 1, "unbreaking")
                item = convert(entry)
                self.assertEqual(item["id"], name)
                self.assertEqual(item["components"], {"minecraft:damage": durability - 1,
                    "minecraft:repair_cost": 7, "minecraft:enchantments": {"levels": {"minecraft:unbreaking": 3}}})
                entry["tag"]["Damage"] += 1
                with self.assertRaises(Refused):
                    convert(entry)

    def test_equipment_rejects_conflicts_and_extra_data(self):
        for entry in (make_stack("iron_sword", 0, "fortune"), make_stack("netherite_boots", 481, "protection"),
                      make_stack("diamond_pickaxe", -1), make_stack("bow", 3, "power", 6),
                      make_stack("iron_shovel", 250), make_stack("diamond_hoe", 1, "mending", 2),
                      make_stack("iron_chestplate", 240, "protection"), make_stack("mod:pickaxe")):
            with self.subTest(entry=entry), self.assertRaises(Refused):
                convert(entry)
        for change in [dict(RepairCost=-1), dict(RepairCost=lab.Short(7)), dict(Unbreakable=1),
                       dict(Enchantments=[]), dict(display=dict(Name='"Name"', Lore=[{}]))]:
            stack = make_stack()
            stack["tag"].update(change)
            with self.subTest(change=change), self.assertRaises(Refused):
                convert(stack)
        for key in ("fortune", "silk_touch"):
            stack = make_stack(enchant="fortune")
            stack["tag"]["Enchantments"].append(dict(id="minecraft:" + key, lvl=lab.Short(1)))
            with self.assertRaises(Refused):
                convert(stack)

    def test_materials_are_plain_and_bounded(self):
        self.assertEqual(len(MATERIALS), 15)
        for item in ITEMS.split():
            stack = dict(id="minecraft:" + item, Count=lab.Byte(64), Slot=lab.Byte(26))
            self.assertEqual(convert(stack), {"id": stack["id"], "count": 64})
            for change in (dict(tag={}), dict(Count=lab.Byte(65)), dict(Count=lab.Byte(0))):
                with self.assertRaises(Refused):
                    convert(dict(stack, **change))


class Containers(unittest.TestCase):
    setUp = lab.Rescue.setUp
    seed = lab.Rescue.seed
    plan = lab.Rescue.plan
    apply = lab.Rescue.apply

    def test_dyes_and_automatic_recheck(self):
        def fill(a, b):
            for chunk in (a, b):
                items = chunk["block_entities"][0]["Items"]
                template = items.pop()
                for i, color in enumerate(COLORS.split()):
                    entry = deepcopy(template)
                    entry.update(id="minecraft:" + color + "_shulker_box", Slot=lab.Byte(i))
                    if chunk is a:
                        entry["tag"]["BlockEntityTag"]["Items"].append(make_stack("iron_sword", 13, "sharpness"))
                    items.append(entry)
        self.seed(alter=fill)
        def scan(path):
            return desktop.compare(self.old, path, local=True)
        choices = desk_rescue.candidates(scan(self.new))
        self.assertEqual(len(choices), 16)
        self.slots = [tuple(r["slot"]) for r in choices]
        self.apply(self.plan()["pin"])
        diff = scan(self.out / "ready")
        self.assertEqual(diff["inner"], {"aligned": 16, "changed": 0, "unknown": 0})
        self.assertFalse(desk_rescue.candidates(diff))
        def changed(a, b):
            fill(a, b)
            lab.first(a)["tag"]["BlockEntityTag"]["Items"][-1]["tag"]["RepairCost"] = 3
        self.seed(alter=changed)
        self.assertEqual(scan(self.out / "ready")["inner"]["changed"], 1)

    def test_different_color_and_wrong_block_entity_id_refused(self):
        for mode in ("color", "entity"):
            def mismatch(a, b):
                lab.first(a)["id"] = "minecraft:gray_shulker_box"
                lab.first(b)["id"] = "minecraft:light_gray_shulker_box" if mode == "color" else lab.first(a)["id"]
                if mode == "entity":
                    lab.first(a)["tag"]["BlockEntityTag"]["id"] = lab.first(a)["id"]
            self.seed(alter=mismatch)
            with self.subTest(mode=mode), self.assertRaises(Refused):
                self.plan()

    def test_hosts_slot_bounds_and_loot(self):
        for host, limit in (("barrel", 27), ("trapped_chest", 27), ("dropper", 9), ("dispenser", 9)):
            for slot, loot in ((limit - 1, False), (limit, False), (0, True)):
                def change(a, b):
                    for c in (a, b):
                        block = c["block_entities"][0]
                        block["id"] = "minecraft:" + host
                        c["sections"][0]["block_states"]["palette"][0]["Name"] = block["id"]
                        lab.first(c)["Slot"] = lab.Byte(slot)
                    if loot:
                        b["block_entities"][0]["LootTable"] = "example:table"
                self.seed(alter=change)
                self.slots = [(-1, 70, -1, slot)]
                with self.subTest(host=host, slot=slot):
                    if slot < limit and not loot:
                        self.assertEqual(self.plan()["plan"]["changes"][0]["chest"], "minecraft:" + host)
                        self.assertEqual(len(desk_rescue.candidates(desktop.compare(
                            self.old, self.new, local=True))), 1)
                    else:
                        with self.assertRaises(Refused):
                            self.plan()


if __name__ == "__main__":
    unittest.main()
