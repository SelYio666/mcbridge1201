"""Offline CLI contracts on synthetic dual-version worlds. No game or network."""
from collections import defaultdict
from copy import deepcopy
import gzip
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from migration import files, nbt, recovery
from migration.recovery_items import BAG, BOX
import test_inventory as fixtures


# x, z, expected region x/z and header index, outer slot, inner slot, quantity.
CASES = [
    (-1, -1, -1, -1, 1023, 0, 26, 1),
    (-513, 512, -2, 1, 31, 3, 1, 8),
    (511, 511, 0, 0, 1023, 7, 5, 16),
    (512, -512, 1, -1, 0, 11, 9, 24),
    (-512, 0, -1, 0, 0, 15, 13, 32),
    (17, 33, 0, 0, 65, 20, 17, 40),
    (0, 0, 0, 0, 0, 23, 21, 48),
    (16385, -16385, 32, -33, 992, 26, 0, 64),
]


class Byte(int):
    pass


class Short(int):
    pass


base_payload = fixtures.payload


def typed(value):
    if isinstance(value, Byte):
        return 1, struct.pack(">b", value)
    if isinstance(value, Short):
        return 2, struct.pack(">h", value)
    return base_payload(value)


def pair(case, bag=False):
    x, z, rx, rz, index, outer, inner, count = case
    item = {"Slot": inner if bag else Byte(inner), "id": "minecraft:diamond", "Count": Byte(count)}
    if bag:
        items = [dict(Slot=s, id="minecraft:air", Count=Byte(0)) for s in range(27)]
        items[inner] = item
        tag = dict(Inventory=dict(Items=items, Size=27), Tier=0, StorageSlots=27,
                   UpgradeSlots=2, ToolSlots=2, SleepingBagColor=-1, RenderInfo={})
    else:
        tag = dict(BlockEntityTag=dict(id=BOX, Items=[item]))
    name = BAG if bag else BOX
    chest = "minecraft:chest"
    old = dict(Slot=Byte(outer), id=name, Count=Byte(1), tag=tag)
    new = dict(Slot=Byte(outer), id=name, count=1)
    if bag:
        new["components"] = {"minecraft:custom_data": deepcopy(tag)}
    records = []
    for stack, version in ((old, 3465), (new, 3955)):
        block = dict(x=x, y=70, z=z, id=chest, keepPacked=Byte(0), Items=[stack])
        section = dict(Y=Byte(4), block_states=dict(palette=[dict(Name=chest)]))
        records.append(dict(DataVersion=version, xPos=x // 16, zPos=z // 16, Status="minecraft:full",
                            block_entities=[block], sections=[section], unrelated=fixtures.Long(42)))
    return records


def first(chunk):
    return chunk["block_entities"][0]["Items"][0]


def level(world, version, seed=234):
    info = dict(DataVersion=version, WorldGenSettings=dict(seed=fixtures.Long(seed)))
    (world / "level.dat").write_bytes(gzip.compress(fixtures.root(dict(Data=info))))


def read(world, case):
    x, z, rx, rz, index, *_ = case
    region = (world / f"region/r.{rx}.{rz}.mca").read_bytes()
    pos = int.from_bytes(region[index*4:index*4+3], "big") * 4096
    size, = struct.unpack_from(">I", region, pos)
    return nbt.Decoder(zlib.decompress(region[pos+5:pos+4+size])).root()


class Rescue(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.old, self.new, self.out = [self.base / n for n in ("old", "new", "result")]
        self.slots = []
        for world, version in ((self.old, 3465), (self.new, 3955)):
            (world / "region").mkdir(parents=True)
            level(world, version)
            (world / "other.bin").write_bytes(b"unchanged")
        self.seed()

    def seed(self, cases=CASES[:1], bag=False, alter=None):
        regions = defaultdict(list)
        self.slots = []
        for case in cases:
            x, z, rx, rz, index, outer, _, _ = case
            self.slots.append((x, 70, z, outer))
            records = pair(case, bag)
            if alter:
                alter(*records)
            for root, data in zip((self.old, self.new), records):
                regions[root / f"region/r.{rx}.{rz}.mca"].append((index, 2, data))
        with patch.object(fixtures, "payload", typed):
            for path, rows in regions.items():
                path.write_bytes(fixtures.region(rows))

    def cli(self, *args, code=0):
        cmd = [sys.executable, "-B", str(Path(__file__).with_name("rescue.py")),
               str(self.old), str(self.new)]
        cmd += ["--slot=" + ",".join(map(str, slot)) for slot in self.slots]
        result = subprocess.run(cmd + list(map(str, args)), capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        if not code:
            return json.loads(result.stdout)

    def plan(self):
        return recovery.recover(self.old, self.new, self.slots)

    def apply(self, pin):
        return recovery.recover(self.old, self.new, self.slots, self.out, pin)

    def test_cli_eight_locations_and_no_replay(self):
        self.seed(CASES)
        before = [files.inventory(p) for p in (self.old, self.new)]
        preview = self.cli()
        self.assertEqual(preview["status"], "preview")
        self.assertFalse(self.out.exists())
        self.slots.reverse()
        applied = self.cli("--output", self.out, "--confirm", preview["pin"])
        self.assertEqual(applied, dict(preview, status="ready"))
        self.assertEqual(len(applied["plan"]["changes"]), 8)
        self.assertEqual(before, [files.inventory(p) for p in (self.old, self.new)])
        result = self.out / "ready"
        self.assertEqual(files.fingerprint(files.inventory(result)[0]), preview["plan"]["result"])
        self.assertEqual((result / "other.bin").read_bytes(), b"unchanged")
        for case in CASES:
            record = read(result, case)
            self.assertEqual(record["unrelated"], 42)
            item = first(record)
            self.assertEqual(item.kinds["Slot"], 1)
            self.assertEqual(item["Slot"], case[-3])
            self.assertEqual(item["components"]["minecraft:container"],
                             [{"slot": case[-2], "item": {"id": "minecraft:diamond", "count": case[-1]}}])
        with self.assertRaises(ValueError):
            recovery.recover(self.old, result, self.slots)

    def test_legacy_bag_and_named_tool(self):
        def tool(old, new):
            tag = first(old)["tag"]
            tag["Inventory"]["Items"][12] = dict(
                Slot=12, id="minecraft:diamond_pickaxe", Count=Byte(1),
                tag=dict(Damage=932, display=dict(Name='{"text":"矿工"}'),
                         Enchantments=[dict(id="minecraft:efficiency", lvl=Short(2))]))
            first(new)["components"]["minecraft:custom_data"] = deepcopy(tag)
        self.seed(bag=True, alter=tool)
        self.apply(self.plan()["pin"])
        components = first(read(self.out / "ready", CASES[0]))["components"]
        self.assertNotIn("minecraft:custom_data", components)
        rows = components["travelersbackpack:backpack_container"]
        self.assertEqual(len(rows), 27)
        self.assertEqual(rows[26]["item"]["count"], 1)
        self.assertEqual(rows[12]["item"]["components"],
                         {"minecraft:damage": 932, "minecraft:custom_name": '{"text":"矿工"}',
                          "minecraft:enchantments": {"levels": {"minecraft:efficiency": 2}}})

    def test_mixed_slots_in_one_iron_chest_leave_neighbor_alone(self):
        def mixed(old, new):
            for chunk, bag in zip((old, new), pair(CASES[0], True)):
                block = chunk["block_entities"][0]
                block["id"] = "more_chests:iron_chest"
                chunk["sections"][0]["block_states"]["palette"][0]["Name"] = block["id"]
                other = first(bag)
                other.pop("components", None)
                other["Slot"] = Byte(45)
                block["Items"].insert(0, other)
                block["Items"].append(dict(Slot=Byte(30), id="other:keep", custom=fixtures.Long(22)))
        self.seed(alter=mixed)
        self.slots.append((-1, 70, -1, 45))
        self.apply(self.plan()["pin"])
        a, b, neighbor = read(self.out / "ready", CASES[0])["block_entities"][0]["Items"]
        self.assertIn("travelersbackpack:backpack_container", a["components"])
        self.assertIn("minecraft:container", b["components"])
        self.assertEqual(neighbor.kinds["custom"], 4)
        self.assertEqual(neighbor["custom"], 22)

    def test_conflicts_abort_whole_request(self):
        for action in [
            lambda a, b: first(b).update(id=BAG),
            lambda a, b: first(b).update(count=2),
            lambda a, b: first(b).update(components={"minecraft:container": []}),
            lambda a, b: first(a)["tag"].update(extra=1),
            lambda a, b: first(a)["tag"]["BlockEntityTag"]["Items"][0].update(Count=Byte(65)),
            lambda a, b: first(a)["tag"]["BlockEntityTag"]["Items"][0].update(id="other:ore"),
            lambda a, b: first(a)["tag"]["BlockEntityTag"]["Items"][0].update(Slot=2),
            lambda a, b: b["block_entities"][0]["Items"].append(first(b)),
            lambda a, b: b["block_entities"][0]["Items"].clear(),
            lambda a, b: b["sections"][0]["block_states"]["palette"][0].update(Name="minecraft:air"),
            lambda a, b: b.update(xPos=7),
            lambda a, b: a.update(DataVersion=3955),
        ]:
            with self.subTest(action=action):
                self.seed(CASES[:2], alter=lambda a, b: action(a, b) if b["xPos"] == -1 else None)
                with self.assertRaises(ValueError):
                    self.plan()
                self.assertFalse(self.out.exists())

    def test_reject_legacy_divergence_including_type(self):
        for count in [1, Byte(2)]:
            def conflict(old, new):
                data = first(new)["components"]["minecraft:custom_data"]
                data["Inventory"]["Items"][26].update(Count=count)
            self.seed(bag=True, alter=conflict)
            with self.assertRaises(ValueError):
                self.plan()

    def test_pin_and_destination(self):
        pin = self.plan()["pin"]
        self.cli("--output", self.out, code=2)
        self.cli("--confirm", pin, code=2)
        for path in (self.old / "inner", self.new, self.base):
            with self.assertRaises(ValueError):
                recovery.recover(self.old, self.new, self.slots, path, pin)
        for world in (self.old, self.new):
            (world / "other.bin").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                self.apply(pin)
            (world / "other.bin").write_bytes(b"unchanged")
        self.assertFalse(self.out.exists())
        self.slots *= 2
        self.cli(code=2)

    def test_wrong_seed_and_invalid_region(self):
        level(self.new, 3955, 999)
        with self.assertRaises(ValueError):
            self.plan()
        level(self.new, 3955)
        path = self.new / "region/r.-1.-1.mca"
        original = path.read_bytes()
        for data in (original[:-1], original[4092:4096] + original[4:],
                     original[:8196] + b"\x82" + original[8197:]):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.plan()

    def test_interrupted_copy_never_publishes(self):
        pin = self.plan()["pin"]
        with patch.object(recovery.snapshot, "copy_tree", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.apply(pin)
        self.assertFalse((self.out / "ready").exists())

    def test_late_change_never_publishes(self):
        pin = self.plan()["pin"]
        copy = recovery.snapshot.copy_tree

        def change(*args):
            copy(*args)
            (self.old / "other.bin").write_bytes(b"modified externally")

        with patch.object(recovery.snapshot, "copy_tree", change):
            with self.assertRaises(ValueError):
                self.apply(pin)
        self.assertFalse((self.out / "ready").exists())


if __name__ == "__main__":
    unittest.main()
