"""Disposable Java NBT, region and Fabric fixtures. No game files or downloads."""
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zipfile
import zlib

from migration import files, mods, nbt, world

TOOLS = Path(__file__).resolve().parent
PERSON = uuid.UUID("11111111-1111-1111-1111-111111111111")


def string(text):
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


class Long(int):
    """Write explicit TAG_Long values in disposable NBT fixtures."""


def payload(value):
    if isinstance(value, Long):
        return 4, struct.pack(">q", value)
    if isinstance(value, int):
        return 3, struct.pack(">i", value)
    if isinstance(value, str):
        return 8, string(value)
    if isinstance(value, uuid.UUID):
        return 11, struct.pack(">i", 4) + value.bytes
    if isinstance(value, list):
        return 9, struct.pack(">Bi", 10, len(value)) + b"".join(payload(v)[1] for v in value)
    result = bytearray()
    for key, entry in value.items():
        tag, raw = payload(entry)
        result += bytes([tag]) + string(key) + raw
    return 10, bytes(result) + b"\0"


def root(obj):
    return b"\x0a\0\0" + payload(obj)[1]


def stack(count=7, slot=0):
    return {"id": "minecraft:diamond", "Count": count, "Slot": slot}


def chunk(x=0, z=0, contents=None):
    return {"DataVersion": 3465, "xPos": x, "zPos": z,
            "block_entities": [{"id": "minecraft:chest", "x": x * 16, "y": 70, "z": z * 16,
                                "Items": [stack()] if contents is None else contents}]}


def region(rows):
    data = bytearray(8192)
    for slot, codec, record in rows:
        raw = root(record)
        data_bytes = {1: gzip.compress, 2: zlib.compress}.get(codec, bytes)(raw)
        offset = len(data) // 4096
        struct.pack_into(">I", data, slot * 4, offset * 256 + 1)
        data += struct.pack(">IB", len(data_bytes) + 1, codec) + data_bytes
        data += b"\0" * (-len(data) % 4096)
    return data


def player(count):
    return {"UUID": PERSON, "Inventory": [stack(count)], "EnderItems": [stack(41)]}


def jar(path, mod_id, version, **props):
    doc = {"schemaVersion": 1, "id": mod_id, "version": "1.0",
           "depends": {"minecraft": version, "fabricloader": ">=0.15.0"}, **props}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fabric.mod.json", json.dumps(doc))
        archive.writestr("assets/non-code", "ignored")


def pack(path, folder, game, project="AA12"):
    entries = []
    for file in folder.glob("*.jar"):
        entries.append({"path": "mods/" + file.name, "fileSize": file.stat().st_size,
                        "hashes": {"sha512": hashlib.sha512(file.read_bytes()).hexdigest()},
                        "downloads": ["https://cdn.modrinth.com/data/" + project + "/versions/BB/file.jar"]})
    doc = {"game": "minecraft", "dependencies": {"minecraft": game, "fabric-loader": "0.16.10"},
           "files": entries}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("modrinth.index.json", json.dumps(doc))


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.world = self.base / "世界"
        self.region = self.world / "region/r.0.0.mca"
        self.region.parent.mkdir(parents=True)
        self.region.write_bytes(region([(0, 2, chunk())]))
        self.data = self.world / "playerdata"
        self.data.mkdir()
        self.level()
        self.old, self.new = self.base / "old", self.base / "new"
        self.old.mkdir()
        self.new.mkdir()
        self.a, self.b = self.base / "a.mrpack", self.base / "b.mrpack"

    def cli(self, *args, reject=False):
        proc = subprocess.run([sys.executable, "-B", TOOLS / "inventory.py", *args],
                              capture_output=True, cwd=self.base, timeout=20)
        self.assertEqual(proc.returncode, 2 if reject else 0, proc.stderr)
        self.assertFalse(proc.stdout if reject else proc.stderr)
        return json.loads(proc.stderr if reject else proc.stdout)

    def level(self, **props):
        raw = root({"Data": {"DataVersion": 3465, **props}})
        (self.world / "level.dat").write_bytes(gzip.compress(raw))

    def scan(self):
        return world.scan_world(self.world)

    def test_three_codecs_negative_coordinates_and_custom_dimension(self):
        self.region.write_bytes(region([(i, i+1, chunk(i)) for i in range(3)]))
        extra = self.world / "dimensions/demo/layer/sky/region/r.-1.-1.mca"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(region([(1023, 1, chunk(-1, -1))]))
        before = files.inventory(self.world)
        result = self.cli("world", self.world)
        self.assertEqual(result["status"], "scanned")
        self.assertEqual([d["chunksRead"] for d in result["dimensions"]], [3, 1])
        self.assertEqual(result["containers"][-1]["dimension"], "demo:layer/sky")
        self.assertEqual(result["containers"][-1]["pos"], [-16, 70, -16])
        self.assertEqual(files.inventory(self.world), before)

    def test_truncated_region_preserves_other_reads_and_flags_unknown_header(self):
        self.region.write_bytes(region([(0, 2, chunk()), (1, 2, chunk(1))])[:-4096])
        report = self.scan()
        dim = report["dimensions"][0]
        self.assertEqual((dim["chunksAllocated"], dim["chunksRead"], dim["bad"]), (2, 1, 1))
        self.assertEqual(dim["regions"][0]["problems"][0]["reason"], "outside_region")
        self.assertEqual(len(report["containers"]), 1)
        self.region.with_name("r.1.0.mca").write_bytes(b"x")
        dim = self.scan()["dimensions"][0]
        self.assertIsNone(dim["chunksAllocated"])
        self.assertEqual(dim["observedRead"], 1)
        self.assertEqual(dim["problemRegions"], ["r.0.0.mca", "r.1.0.mca"])

    def test_overlapping_sectors_invalidate_both(self):
        raw = region([(0, 2, chunk())])
        raw[4:8] = raw[:4]
        self.region.write_bytes(raw)
        result = self.scan()
        self.assertEqual(result["dimensions"][0]["bad"], 2)
        self.assertEqual(result["containers"], [])

    def test_unreadable_region_does_not_discard_readable_neighbor(self):
        other = self.region.with_name("r.1.0.mca")
        other.touch()
        def flaky(path):
            if path == other:
                raise PermissionError
            return files.reader(path)
        with patch("migration.regions.reader", flaky):
            result = self.scan()
        dim = result["dimensions"][0]
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(dim["chunksRead"])
        self.assertEqual(dim["observedRead"], 1)
        self.assertEqual(dim["regions"][1]["issues"], ["read_failed"])
        self.assertEqual(len(result["containers"]), 1)

    def test_mixed_old_chunk_is_unknown_not_empty(self):
        self.region.write_bytes(region([(0, 2, dict(chunk(), DataVersion=2400))]))
        dim = self.scan()["dimensions"][0]
        self.assertEqual((dim["bad"], dim["unknown"]), (0, 1))

    def test_bad_coord_external_codec_and_missing_dimension(self):
        self.level(WorldGenSettings={"dimensions": {"demo:other": {}}})
        self.region.write_bytes(region([(0, 2, chunk(1)), (1, 130, chunk(1)), (2, 4, chunk(2))]))
        result = self.scan()
        self.assertEqual(result["status"], "partial")
        dim, absent = result["dimensions"]
        self.assertEqual((dim["bad"], dim["unknown"], dim["chunksRead"]), (1, 2, 0))
        self.assertIsNone(absent["chunksRead"])
        self.assertIsNone(result["observedDirectSlots"]["containers"]["items"])

    def test_text_and_invalid_nbt(self):
        encoded = b"\x0a\0\0\x08\0\x01k\0\x08\xc0\x80\xed\xa0\xbd\xed\xb8\x80\0"
        self.assertEqual(nbt.Decoder(encoded).root()["k"], "\0😀")
        for raw in (root({}) + b"\0", root({"x": 1})[:-1], b"\x0a\0\0\x09\0\0\x01\xff\xff\xff\xff"):
            with self.assertRaises(ValueError):
                nbt.Decoder(raw).root()
        with self.assertRaises(ValueError):
            nbt.inflate(zlib.compress(b"test") + b"x", 2)
        with self.assertRaises(nbt.Unknown):
            nbt.inflate(zlib.compress(bytes(nbt.MAX_BYTES+1)), 2)

    def test_player_two_files_same_uuid_and_reordered_stacks(self):
        record = player(5)
        record["Inventory"].append(stack(10, 2))
        self.level(Player=record)
        record["Inventory"].reverse()
        (self.data / f"{PERSON}.dat").write_bytes(gzip.compress(root(record)))
        r = self.scan()
        self.assertEqual(len(r["players"]), 1)
        self.assertEqual(len(r["players"][0]["sources"]), 2)
        self.assertNotIn(str(PERSON), json.dumps(r))
        self.assertEqual(r["observedDirectSlots"]["inventory"]["items"]["minecraft:diamond"], 15)
        self.assertEqual(r["observedDirectSlots"]["ender"]["items"]["minecraft:diamond"], 41)

    def test_only_conflicting_inventory_excluded(self):
        self.level(Player=player(17))
        (self.data / f"{PERSON}.dat").write_bytes(gzip.compress(root(player(5))))
        r = self.scan()
        self.assertEqual(r["status"], "partial")
        self.assertEqual(len(r["players"][0]["InventoryVariants"]), 2)
        self.assertIsNone(r["observedDirectSlots"]["inventory"]["items"])
        self.assertEqual(r["observedDirectSlots"]["ender"]["items"]["minecraft:diamond"], 41)

    def test_unknown_player_and_unreadable_dat(self):
        (self.data / "bad.dat").write_bytes(b"bad")
        (self.data / "other.dat").write_bytes(gzip.compress(root(player(9))))
        r = self.scan()
        self.assertEqual(len(r["playerProblems"]), 2)
        self.assertEqual(r["players"], [])
        self.assertIsNone(r["observedDirectSlots"]["ender"]["items"])

    def test_unresolved_loot_and_duplicate_slots_are_not_empty(self):
        for loot in (False, True):
            record = chunk(contents=[stack(), stack()])
            if loot:
                record["block_entities"][0]["LootTable"] = "demo:unopened"
            self.region.write_bytes(region([(0, 2, record)]))
            r = self.scan()
            self.assertIsNone(r["containers"][0]["items"])
            self.assertEqual(len(r["containerProblems"]), 1)

    def test_modern_missing_count_and_double_chest_position(self):
        self.level(DataVersion=3955)
        record = chunk()
        record["DataVersion"] = 3955
        self.region.write_bytes(region([(0, 2, record)]))
        self.assertIsNone(self.scan()["containers"][0]["items"])
        record["block_entities"][0]["Items"] = [{"Slot": 0, "count": 8, "id": "minecraft:coal"}]
        self.region.write_bytes(region([(0, 2, record)]))
        self.assertEqual(self.scan()["containers"][0]["items"][0]["count"], 8)
        record["block_entities"] *= 2
        self.region.write_bytes(region([(0, 2, record)]))
        self.assertEqual(self.scan()["containers"], [])

    def test_reject_locked_and_unsupported_world(self):
        lock = self.world / "session.lock"
        lock.write_bytes(b"abc")
        with files.reader(lock):
            self.cli("world", self.world, reject=True)
        self.level(DataVersion=45)
        self.cli("world", self.world, reject=True)

    def test_native_needs_both_file_hashes_and_same_project(self):
        jar(self.old / "x.jar", "demo", "1.20.1")
        jar(self.new / "y.jar", "demo", ">=1.21 <1.22")
        pack(self.a, self.old, "1.20.1")
        pack(self.b, self.new, "1.21.1")
        args = ("mods", self.old, self.new, "--source-pack", self.a, "--target-pack", self.b)
        self.assertEqual(self.cli(*args)["totals"]["native"], 1)
        self.assertEqual(mods.compare_mods(self.old, self.new)["totals"]["candidate"], 1)
        pack(self.b, self.new, "1.21.1", "other")
        self.assertEqual(self.cli(*args)["totals"]["candidate"], 1)
        jar(self.new / "y.jar", "demo", "1.21.1")
        self.assertEqual(self.cli(*args)["totals"]["unknown"], 1)
        self.cli("mods", self.old, self.new, "--source-pack", self.b, reject=True)

    def test_aliases_and_duplicate_ids_not_promoted(self):
        jar(self.old / "old.jar", "example", "1.20.x")
        jar(self.new / "one.jar", "example", "~1.21")
        jar(self.new / "second.jar", "different", "1.21.1", provides=["example"])
        self.assertEqual(mods.compare_mods(self.old, self.new)["plan"][0]["reason"], "ambiguous_target")
        jar(self.new / "second.jar", "example", "1.21.1")
        result = mods.compare_mods(self.old, self.new)
        self.assertTrue(all(f["issue"] == "duplicate_id" for f in result["target"]["files"]))
        self.assertEqual(result["totals"]["native"], 0)

    def test_wrong_game_wrong_loader_broken_jar_and_nonstandard_json(self):
        jar(self.old / "actual.jar", "example", "1.20.1")
        jar(self.new / "1.21.1-fabric.jar", "example", "1.20.x")
        (self.old / "broken.jar").write_bytes(b"not a jar")
        with zipfile.ZipFile(self.old / "forge.jar", "w") as z:
            z.writestr("META-INF/mods.toml", "ignored")
        with zipfile.ZipFile(self.old / "duplicate.jar", "w") as z:
            z.writestr("fabric.mod.json", '{"id":"old","id":"new","version":"1"}')
        with zipfile.ZipFile(self.old / "description.jar", "w") as z:
            z.writestr("fabric.mod.json", '{"id":"text","version":"1","description":"a\nb"}')
        report = mods.compare_mods(self.old, self.new)
        self.assertEqual(report["totals"], {"native": 0, "candidate": 0, "gap": 2, "unknown": 3})
        self.assertEqual(report["target"]["files"][0]["issue"], "version_mismatch")
        self.assertEqual(report["source"]["files"][2]["warnings"], ["nonstandard_json_string"])

    def test_version_constraints_are_conservative(self):
        for rule, result in [(">=1.21 <1.22", "match"), (["1.20.1", "1.21.1"], "match"),
                             ("1.21", "mismatch"), ("~1.20", "mismatch"), ("1.21.x", "match"),
                             ("*", "unknown"), (None, "unknown"), (">=1.21-rc.1", "match")]:
            self.assertEqual(mods.matches(rule, "1.21.1"), result)

    def test_stable_releases_against_prerelease_bounds(self):
        for rule, result in [
            (">=1.21- <1.21.2-", "match"), ("~1.21-", "match"), ("~1.20-", "mismatch"),
            (">1.21.1-", "match"), ("=1.21.1-", "mismatch"), ("<1.21.1-", "mismatch"),
            ("<=1.21.1-beta.2", "mismatch"), (">=1.21.2-rc.1", "mismatch"),
            ("1.21.1-rc.1", "mismatch"), (">1.21.1-beta.4", "match"),
            (">=1.21.1-rc.", "unknown"), (">=1.21.1-alpha.2", "unknown"),
            (">=1.21.1--", "unknown"), (">=1.21-rc.1garbage", "unknown"),
        ]:
            with self.subTest(rule=rule):
                self.assertEqual(mods.matches(rule, "1.21.1"), result)
        self.assertEqual(mods.matches(">=1.21-", "1.21.1-rc.1"), "unknown")

    def test_loader_star_requires_known_loader_and_game_evidence(self):
        for current in ("0.15.11", "0.16.10"):
            for rule, result in [("*", "match"), (["*", "0.18.0"], "match"), (None, "unknown"),
                                 ("", "unknown"), ([], "unknown"), ("**", "unknown")]:
                self.assertEqual(mods.matches(rule, current, loader=True), result)
        self.assertEqual(mods.matches("*", None, loader=True), "unknown")
        jar(self.old / "x.jar", "demo", ">=1.20 <1.20.2-")
        pack(self.a, self.old, "1.20.1")
        for rule, reason in [(">=1.21-beta.2", "same_project_pinned_files"),
                             (None, "game_rule_missing"), ("*", "game_rule_unconfirmed"),
                             ("<1.21.1-", "version_mismatch")]:
            depends = {"fabricloader": "*"}
            if rule is not None:
                depends["minecraft"] = rule
            jar(self.new / "y.jar", "demo", None, depends=depends)
            pack(self.b, self.new, "1.21.1")
            result = mods.compare_mods(self.old, self.new, self.a, self.b)
            self.assertEqual(result["plan"][0]["reason"], reason)
            self.assertEqual(mods.compare_mods(self.old, self.new)["totals"]["native"], 0)

    def test_candidate_identity_and_project_evidence(self):
        def file(mod_id, project, *aliases):
            return dict(id=mod_id, file=mod_id+".jar", project=project, provides=aliases,
                        warnings=[], issue=None, minecraft="match", requires={"minecraft": "1.21.x"})

        def group(*rows):
            return {"files": list(rows), "missingFromDirectory": []}

        unrelated = file("other", "B")
        same = file("demo", "A")
        for project, targets, status, count in [
            ("A", [unrelated], "gap", 0),
            ("A", [file("alias", "B", "demo")], "candidate", 1),
            ("A", [file("renamed", "A")], "candidate", 1),
            ("A", [file("demo", "B")], "candidate", 1),
            (None, [file("demo", None)], "candidate", 1),
            ("A", [same], "native", 1),
            ("A", [file("demo", "B"), file("renamed", "A")], "candidate", 2),
            ("A", [same, unrelated], "native", 1),
        ]:
            source = group(file("demo", project))
            with self.subTest(project=project, targets=targets), patch.object(
                    mods, "scan_mods", side_effect=[source, group(*targets)]):
                row = mods.compare_mods(self.old, self.new)["plan"][0]
                self.assertEqual((row["status"], len(row["targets"])), (status, count))

    def test_missing_target_pack_entry_and_empty_directory(self):
        jar(self.old / "one.jar", "example", "1.20.1")
        target = self.new / "one.jar"
        jar(target, "example", "1.21.1")
        pack(self.b, self.new, "1.21.1")
        target.unlink()
        result = mods.compare_mods(self.old, self.new, target_pack=self.b)
        self.assertEqual(result["totals"]["gap"], 1)
        self.assertEqual(result["target"]["missingFromDirectory"], ["one.jar"])
        self.assertIn("target_empty", result["notes"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
