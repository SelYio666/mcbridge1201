"""End-to-end comparison checks on disposable worlds. Does not launch Minecraft."""
import gzip
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from migration import files, nbt
from migration.audit import block_state
from migration.compare import compare
from migration.difference import html
from test_inventory import Long, PERSON, TOOLS, chunk, player, region, root, stack, string

NAME = 'Secret</script><script>alert(42)</script>'
ENCHANT = "minecraft:unbreaking"
MARKER = "demo:sealed_crate"


def pick(modern=False):
    base = {"id": "minecraft:diamond_pickaxe", "Slot": 4}
    if modern:
        return dict(base, count=1, components={
            "minecraft:damage": 12, "minecraft:custom_name": json.dumps(NAME),
            "minecraft:enchantments": {"levels": {ENCHANT: 2}},
            "minecraft:custom_data": {"privateKey": 7}})
    return dict(base, Count=1, tag={"Damage": 12, "display": {"Name": json.dumps({"text": NAME})},
                                  "Enchantments": [{"id": ENCHANT, "lvl": 2}], "privateKey": 7})


def make(folder, version, content, seed=19, **data):
    path = folder / "region/r.0.0.mca"
    path.parent.mkdir(exist_ok=True, parents=True)
    (folder / "level.dat").write_bytes(gzip.compress(root(
        {"Data": {"DataVersion": version, "WorldGenSettings": {"seed": seed}, **data}})))
    path.write_bytes(region([(0, 2, content)]))


def target(*items):
    return dict(chunk(contents=list(items)), DataVersion=3955)


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.left, self.right = self.base / "私人存档一", self.base / "世界二"
        make(self.left, 3465, chunk(contents=[pick()]))
        self.set_target(pick(True))

    def set_target(self, *items):
        make(self.right, 3955, target(*items))

    def result(self, **options):
        return compare(self.left, self.right, **options)

    def cli(self, *args, reject=False):
        proc = subprocess.run([sys.executable, "-B", TOOLS / "compare.py", self.left, self.right, *args],
                              capture_output=True, cwd=self.base, timeout=18)
        self.assertEqual(proc.returncode, 2 if reject else 0, proc.stderr)
        self.assertFalse(proc.stdout if reject else proc.stderr)
        return (proc.stderr if reject else proc.stdout).decode("utf8")

    def test_equivalent_representation_and_read_only(self):
        before = files.inventory(self.base)
        report = json.loads(self.cli())
        self.assertEqual(report["totals"]["aligned"], 1)
        self.assertEqual(report["coverage"]["sourceStacks"], {"observed": 1, "checked": 1})
        self.assertIsNone(report["worldRetention"])
        self.assertEqual(before, files.inventory(self.base))

    def test_each_attribute_detected_independently(self):
        for field, key in [("name", "minecraft:custom_name"), ("damage", "minecraft:damage"),
                           ("enchants", "minecraft:enchantments"), ("custom", "minecraft:custom_data")]:
            with self.subTest(field=field):
                item = pick(True)
                del item["components"][key]
                self.set_target(item)
                row = self.result()["rows"][0]
                self.assertEqual(row["changes"], [field])
                self.assertEqual(row["status"], "changed")
                self.assertTrue(row["action"])

    def test_stored_enchantments_and_order(self):
        extra = {"id": "minecraft:fortune", "lvl": 3}
        book = dict(stack(1), id="minecraft:enchanted_book", tag={"StoredEnchantments": [
            {"id": ENCHANT, "lvl": 2}, extra]})
        make(self.left, 3465, chunk(contents=[book]))
        current = {"Slot": 0, "id": book["id"], "count": 1, "components": {
            "minecraft:stored_enchantments": {"levels": {extra["id"]: 3, ENCHANT: 2}}}}
        self.set_target(current)
        self.assertEqual(self.result()["totals"]["aligned"], 1)
        del current["components"]["minecraft:stored_enchantments"]["levels"][ENCHANT]
        self.set_target(current)
        self.assertEqual(self.result()["rows"][0]["changes"], ["stored"])

    def test_custom_numeric_types_not_collapsed(self):
        from migration.attributes import custom_field
        def sample(kind, fmt):
            raw = b"\x0a\0\0" + bytes([kind]) + string("tag") + struct.pack(fmt, 7) + b"\0"
            return custom_field(nbt.Decoder(raw).root(), "tag")
        self.assertNotEqual(sample(1, ">b"), sample(3, ">i"))

    def test_move_is_reported_at_both_locations(self):
        self.set_target(dict(pick(True), Slot=5))
        a, b = self.result()["rows"]
        self.assertEqual((a["slot"], a["changes"]), (4, ["not_here"]))
        self.assertEqual((b["slot"], b["changes"]), (5, ["new_here"]))
        self.assertEqual(self.result()["coverage"]["sourceStacks"]["checked"], 0)
        report = self.result()
        move, = report["possibleMoves"]
        self.assertEqual(report["missingSlots"], {"total": 1, "nested": 0, "possibleMoves": 1})
        self.assertNotIn("暂停升级 · 原槽未见物品", html(report))
        self.assertEqual((move["source"]["path"], move["target"]["path"]), ([4], [5]))
        self.assertEqual(move["count"], 1)
        self.assertEqual((a["status"], b["status"]), ("changed", "added"))
        self.assertIsNone(report["worldRetention"])

    def test_move_cli_is_redacted_and_has_two_links(self):
        self.set_target(dict(pick(True), Slot=5))
        report = json.loads(self.cli())
        page = self.cli("--format", "html").strip()
        self.assertEqual(page, html(report))
        self.assertIn("可能移位", page)
        for slot in (4, 5):
            self.assertIn(f'href="#G0001-s{slot}"', page)
            self.assertIn(f'id="G0001-s{slot}"', page)
        for text in ("Secret", "minecraft:diamond_pickaxe", "privateKey", "recordSha256", "position"):
            self.assertNotIn(text, page+json.dumps(report))
        local = self.result(local=True)
        self.assertEqual(local["possibleMoves"][0]["id"], "minecraft:diamond_pickaxe")
        self.assertNotIn(NAME, html(local))

    def test_changed_fields_and_counts_are_not_moves(self):
        for key in pick(True)["components"]:
            item = dict(pick(True), Slot=7)
            del item["components"][key]
            self.set_target(item)
            self.assertEqual(self.result()["possibleMoves"], [], key)
        self.set_target(dict(pick(True), Slot=7, count=2))
        self.assertEqual(self.result()["possibleMoves"], [])

    def test_repeated_stacks_even_if_stationary_or_different_counts_block_pairing(self):
        for old, new in [([stack(7), stack(9, 1)], [stack(7, 2), stack(9, 1)]),
                         ([stack(7)], [stack(7, 2), stack(7, 3)]),
                         ([stack(7), stack(7, 2)], [stack(7, 1)]),
                         ([stack(7)], [stack(3, 1), stack(4, 2)]),
                         ([stack(3, 1), stack(4, 2)], [stack(7)])]:
            make(self.left, 3465, chunk(contents=old))
            make(self.right, 3465, chunk(contents=new))
            self.assertEqual(self.result()["possibleMoves"], [])

    def test_swap_keeps_both_differences(self):
        make(self.left, 3465, chunk(contents=[stack(6), pick()]))
        self.set_target(dict(pick(True), Slot=0), {"Slot": 4, "id": "minecraft:diamond", "count": 6})
        report = self.result()
        self.assertEqual(report["totals"]["changed"], 2)
        self.assertEqual([(m["source"]["path"], m["target"]["path"]) for m in report["possibleMoves"]],
                         [([0], [4]), ([4], [0])])

    def test_container_to_player_inventory(self):
        make(self.left, 3465, chunk(contents=[pick()]), Player=dict(player(1), Inventory=[], EnderItems=[]))
        make(self.right, 3955, target(), Player=dict(player(1), Inventory=[pick(True)], EnderItems=[]))
        report = self.result()
        move, = report["possibleMoves"]
        self.assertEqual((move["source"]["group"], move["target"]["group"]), ("container", "Inventory"))
        self.assertNotEqual(move["source"]["ref"], move["target"]["ref"])
        self.assertNotIn("actorSha256", json.dumps(report))

    def test_no_moves_for_placeholder_stale_or_unknown_seed(self):
        shifted = dict(pick(True), Slot=5)
        self.set_target(shifted)
        self.assertEqual(self.result(placeholders=[shifted["id"]])["possibleMoves"], [])
        make(self.right, 3955, chunk(contents=[dict(pick(), Slot=5)]))
        self.assertEqual(self.result()["possibleMoves"], [])
        make(self.right, 3955, target(shifted), seed="no seed")
        self.assertEqual(self.result()["possibleMoves"], [])

    def balance(self, left, right, **kwargs):
        make(self.left, 3465, chunk(contents=left))
        make(self.right, 3465, chunk(contents=right))
        return self.result(**kwargs)["quantityBalance"]

    def test_split_merge_and_redistribution_keep_slot_verdicts(self):
        for before, after in [([17], [5, 12]), ([5, 12], [17]), ([5, 12], [9, 8])]:
            report = self.balance([stack(n, i) for i, n in enumerate(before)],
                                  [stack(n, i) for i, n in enumerate(after)])
            row, = report["rows"]
            self.assertEqual((row["before"], row["after"], row["delta"]), (17, 17, 0))
            self.assertEqual((row["beforeStacks"], row["afterStacks"]), (len(before), len(after)))
            self.assertEqual(row["status"], "repacked")
            self.assertEqual(report["summary"]["repacked"], 1)
            self.assertGreater(self.result()["totals"]["changed"], 0)

    def test_partial_reduction_counts_stationary_copies_and_keeps_evidence(self):
        row, = self.balance([stack(20), stack(11, 3)],
                            [stack(4), stack(11, 1), stack(11, 3)])["rows"]
        self.assertEqual((row["before"], row["after"], row["delta"]), (31, 26, -5))
        self.assertEqual(row["status"], "decreased")
        self.assertEqual([e["path"] for e in row["samples"]], [[0], [1]])
        self.assertEqual(row["samples"][0]["before"], 20)
        self.assertEqual(row["samples"][0]["after"], 4)
        self.assertIn("减少 5", html(self.result()))

    def test_different_ids_do_not_offset(self):
        r = self.balance([stack(7)], [dict(stack(7), id="demo:amber")], local=True)
        self.assertEqual({s["id"]: s["delta"] for s in r["rows"]},
                         {"minecraft:diamond": -7, "demo:amber": 7})
        self.assertEqual((r["summary"]["decreased"], r["summary"]["increased"]), (1, 1))
        self.assertNotIn("demo:amber", json.dumps(self.result())+html(self.result()))

    def test_same_quantity_with_changed_enchantments_is_separate(self):
        item = pick(True)
        del item["components"]["minecraft:enchantments"]
        self.set_target(item)
        public = self.result()
        row, = public["quantityBalance"]["rows"]
        self.assertEqual((row["status"], row["delta"]), ("attributes", 0))
        self.assertIn("数量相同，属性分布不同", html(public))
        self.assertEqual(public["rows"][0]["changes"], ["enchants"])
        self.assertNotIn("Secret", json.dumps(public)+html(public))

    def test_repeated_attribute_variants_count_units_not_stacks(self):
        worn = dict(stack(3), tag={"Damage": 1})
        r = self.balance([worn, stack(5, 1)], [dict(worn, Count=5), stack(3, 1)])
        self.assertEqual(r["rows"][0]["status"], "attributes")
        r = self.balance([worn, stack(5, 1)], [dict(worn, Slot=1), stack(5)])
        self.assertEqual(r["rows"][0]["status"], "steady")

    def test_empty_unknown_and_blocked_are_not_zero_inventory(self):
        r = self.balance([stack()], [dict(stack(), id=MARKER)], placeholders=[MARKER])
        self.assertEqual((r["state"], r["excludedSlots"], r["rows"]), ("no_data", 1, []))
        make(self.right, 3955, dict(target(), block_entities=[]))
        r = self.result()["quantityBalance"]
        self.assertEqual((r["excludedGroups"], r["rows"]), (1, []))
        make(self.right, 3955, target(), seed="unknown")
        self.assertEqual(self.result()["quantityBalance"]["state"], "unknown_seed")

    def test_balance_links_are_bounded_but_amounts_complete(self):
        r = self.balance([stack(4, i) for i in range(18)], [])
        row, = r["rows"]
        self.assertEqual((row["before"], row["after"], row["changedSlots"]), (72, 0, 18))
        self.assertEqual(len(row["samples"]), 6)
        self.assertIn('href="#G0001-s0"', html(self.result()))

    def test_quantity_balance_between_inventory_groups(self):
        make(self.left, 3465, chunk(contents=[stack(17)]), Player=dict(player(1), Inventory=[], EnderItems=[]))
        make(self.right, 3465, chunk(contents=[stack(5)]), Player=dict(player(1), Inventory=[stack(12)], EnderItems=[]))
        row, = self.result()["quantityBalance"]["rows"]
        self.assertEqual((row["status"], row["before"], row["after"]), ("repacked", 17, 17))
        self.assertEqual({s["group"] for s in row["samples"]}, {"container", "Inventory"})

    def loot_chunk(self, seed=Long(-812345678901), table="demo:chests/private", **fields):
        data = chunk()
        chest, = data["block_entities"]
        del chest["Items"]
        chest.update(LootTable=table, **fields)
        if seed is not None:
            chest["LootTableSeed"] = seed
        return data

    def check_loot(self, left, right, status, **kwargs):
        make(self.left, 3465, left)
        make(self.right, 3955, dict(right, DataVersion=3955))
        report = self.result(**kwargs)
        row, = report["rows"]
        self.assertEqual(row["loot"]["status"], status)
        self.assertEqual(report["lootTables"]["counts"], {status: 1})
        self.assertEqual(report["lootTables"]["groups"], 1)
        self.assertEqual(report["quantityBalance"]["excludedGroups"], 1)
        self.assertEqual(report["quantityBalance"]["rows"], [])
        self.assertEqual(report["totals"]["aligned"], 0)
        self.assertEqual(report["coverage"]["container"]["checked"], 0)
        self.assertIsNone(report["worldRetention"])
        return report

    def test_pending_loot_reference_never_means_retained_items(self):
        r = self.check_loot(self.loot_chunk(), self.loot_chunk(), "same")
        self.assertEqual(r["rows"][0]["observedStackCounts"], [None, None])
        self.assertEqual(r["rows"][0]["status"], "unverified")
        self.assertIn("战利品表", html(r))
        self.assertNotIn("demo:chests/private", json.dumps(r)+html(r))
        local = self.result(local=True)
        self.assertIn("demo:chests/private", html(local))
        self.assertNotIn("references", r["lootTables"])
        self.assertEqual(local["lootTables"]["references"], [
            {"container": "minecraft:chest", "table": "demo:chests/private", "source": 1, "target": 1}])
        for report in (r, local):
            self.assertNotIn("812345678901", json.dumps(report)+html(report))
        self.assertEqual(html(json.loads(self.cli())), self.cli("--format", "html").strip())

    def test_table_and_seed_changes_are_separate(self):
        for dest, changes in [(self.loot_chunk(table="demo:other"), ["table"]),
                              (self.loot_chunk(Long(0)), ["seed"]),
                              (self.loot_chunk(None), ["seed"]),
                              (self.loot_chunk(Long(1), "demo:other"), ["table", "seed"])]:
            r = self.check_loot(self.loot_chunk(), dest, "changed")
            self.assertEqual(r["rows"][0]["loot"]["changes"], changes)
        self.check_loot(self.loot_chunk(None), self.loot_chunk(None), "unseeded")
        self.check_loot(self.loot_chunk(Long(0)), self.loot_chunk(Long(0)), "same")

    def test_unpaired_loot_records_keep_direction(self):
        empty = dict(chunk(), block_entities=[])
        self.check_loot(empty, self.loot_chunk(), "target_only")
        self.check_loot(self.loot_chunk(), empty, "source_only")

    def test_loot_and_item_records_are_not_paired_as_two_tables(self):
        report = self.check_loot(chunk(), self.loot_chunk(), "items_to_table")
        self.assertEqual(report["lootTables"]["stockedToTable"], 1)
        self.assertIn("暂停升级", html(report))
        r = self.check_loot(chunk(contents=[]), self.loot_chunk(), "items_to_table")
        self.assertEqual(r["lootTables"]["stockedToTable"], 0)
        self.check_loot(self.loot_chunk(), target(pick(True)), "table_to_items")

    def test_bad_loot_data_or_mixed_items_never_match(self):
        for obj in (self.loot_chunk(42), self.loot_chunk("42"), self.loot_chunk(table=""),
                    self.loot_chunk(table="<script>"), self.loot_chunk(Items=[]),
                    self.loot_chunk(Items=[stack()])):
            self.check_loot(obj, self.loot_chunk(), "invalid")

    def test_loot_does_not_override_placeholder_chunk_or_container_flags(self):
        r = self.check_loot(self.loot_chunk(), self.loot_chunk(), "unverified",
                            placeholders=["minecraft:chest"])
        self.assertEqual(r["rows"][0]["status"], "placeholder")
        self.check_loot(self.loot_chunk(), self.loot_chunk(id="minecraft:barrel"), "unverified")
        dest = self.loot_chunk()
        dest["sections"] = [{"Y": 4, "block_states": {"palette": [{"Name": "minecraft:air"}]}}]
        self.check_loot(self.loot_chunk(), dest, "unverified")
        make(self.right, 3955, self.loot_chunk())
        self.assertEqual(self.result()["rows"][0]["loot"]["status"], "unverified")

    def test_unreadable_nonloot_is_not_an_unpaired_table(self):
        invalid = chunk(contents=[stack(), stack()])
        self.check_loot(invalid, self.loot_chunk(), "unverified")
        make(self.right, 3955, target())
        r = self.result()
        self.assertEqual(r["lootTables"]["groups"], 0)
        self.assertEqual(r["quantityBalance"]["excludedGroups"], 1)
        self.assertNotIn("loot", r["rows"][0])

    def test_type_and_amount_change(self):
        self.set_target(dict(pick(True), id="minecraft:stick", count=7))
        self.assertEqual(self.result()["rows"][0]["changes"], ["id", "count"])

    def test_placeholder_item_has_priority_over_identical_count(self):
        self.set_target(dict(pick(True), id=MARKER))
        row = self.result(placeholders=[MARKER])["rows"][0]
        self.assertEqual(row["status"], "placeholder")
        self.assertNotIn(MARKER, json.dumps(row))
        self.assertEqual(self.result()["totals"]["changed"], 1)

    def test_placeholder_block_even_when_saved_item_is_identical(self):
        data = target(pick(True))
        data["sections"] = [{"Y": 4, "block_states": {"palette": [{"Name": MARKER}]}}]
        make(self.right, 3955, data)
        r = self.result(placeholders=[MARKER])
        self.assertEqual(r["totals"]["placeholder"], 1)
        self.assertEqual(r["totals"]["aligned"], 0)
        self.assertEqual(r["coverage"]["sourceStacks"]["checked"], 0)

    def test_missing_stocked_container_with_confirmed_air_is_prominent(self):
        data = target()
        data["block_entities"] = []
        data["sections"] = [{"Y": 4, "block_states": {"palette": [{"Name": "minecraft:air"}]}}]
        make(self.right, 3955, data)
        for local in (False, True):
            report = self.result(local=local)
            row, = report["rows"]
            self.assertEqual(report["stockedAtAir"], 1)
            self.assertEqual(report["missingSlots"]["total"], 0)
            self.assertIn('href="#G0001-sNone"', html(report))
            self.assertEqual(row["status"], "unverified")
            self.assertEqual(row["flags"], ["group_not_found", "target_air"])
            self.assertEqual(row["observedStackCounts"], [1, None])
            self.assertIn("暂停升级", row["action"])
            self.assertIn("1 处原有物品的容器位置已读到空气", html(report))
            self.assertIsNone(report["worldRetention"])
            self.assertEqual(report["coverage"]["sourceStacks"]["checked"], 0)
        self.assertEqual(self.result(placeholders=["minecraft:air"])["stockedAtAir"], 0)

    def test_missing_or_stale_evidence_cannot_claim_air(self):
        for name, version, missing, empty in [
                (None, 3955, True, False), ("minecraft:stone", 3955, True, False),
                ("minecraft:air", 3465, True, False), ("minecraft:air", 3955, False, False),
                ("minecraft:air", 3955, True, True)]:
            with self.subTest(name=name, version=version, missing=missing, empty=empty):
                make(self.left, 3465, chunk(contents=[] if empty else [pick()]))
                data = dict(target(), DataVersion=version)
                if missing:
                    data["block_entities"] = []
                if name:
                    data["sections"] = [{"Y": 4, "block_states": {"palette": [{"Name": name}]}}]
                make(self.right, 3955, data)
                report = self.result()
                self.assertEqual(report["stockedAtAir"], 0)
                self.assertEqual(report["missingSlots"]["total"], 0)
                self.assertNotIn("target_air", report["rows"][0]["flags"])
                self.assertNotIn("处原有物品的容器位置已读到空气", html(report))

    def test_packed_palette_references_exact_cell(self):
        raw = bytearray(2048)
        struct.pack_into(">Q", raw, 0, 16)
        states = {"palette": [{"Name": "minecraft:chest"}, {"Name": MARKER}], "data": (12, bytes(raw))}
        data = {"sections": [{"Y": -1, "block_states": states}]}
        self.assertEqual(block_state(data, (0, -16, 0)), "minecraft:chest")
        self.assertEqual(block_state(data, (1, -16, 0)), MARKER)
        states["data"] = (12, b"")
        self.assertIsNone(block_state(data, (1, -16, 0)))

    def test_same_namespace_unexpected_state_never_passes(self):
        data = target(pick(True))
        data["sections"] = [{"Y": 4, "block_states": {"palette": [{"Name": "minecraft:stone"}]}}]
        make(self.right, 3955, data)
        row = self.result()["rows"][0]
        self.assertEqual(row["status"], "unverified")
        self.assertIn("block_state_conflict", row["flags"])

    def test_large_drawer_counts_preserved_and_special_layout_blocked(self):
        def drawer(version, amount, special=0):
            data = dict(chunk(), DataVersion=version)
            block = data["block_entities"][0]
            block.pop("Items")
            block["id"] = "extended_drawers:drawer"
            block["items"] = [{"item": {"item": "minecraft:emerald"}, "amount": amount,
                               "duping": special}] * 4
            return data
        make(self.left, 3465, drawer(3465, 256))
        make(self.right, 3955, drawer(3955, 255))
        result = self.result()
        self.assertEqual(result["totals"]["changed"], 4)
        self.assertEqual(result["rows"][0]["before"]["count"], 256)
        make(self.right, 3955, drawer(3955, 256, 1))
        self.assertEqual(self.result()["totals"]["unverified"], 1)

    def test_old_player_version_is_unverified_even_if_counts_match(self):
        legacy = dict(player(7), DataVersion=3465)
        make(self.left, 3465, chunk(), Player=legacy)
        make(self.right, 3955, target(), Player=legacy)
        rows = [r for r in self.result()["rows"] if r["group"] != "container"]
        self.assertEqual([r["flags"] for r in rows], [["old_player"], ["old_player"]])

    def test_placeholder_entity_and_suspected_name(self):
        data = target()
        data["block_entities"][0]["id"] = "demo:placeholder"
        make(self.right, 3955, data)
        self.assertEqual(self.result()["totals"]["unverified"], 1)
        self.assertEqual(self.result(placeholders=["demo:placeholder"])["totals"]["placeholder"], 1)

    def test_private_storage_never_passes_on_outer_item_count(self):
        for name, issue in [("minecraft:shulker_box", "nested_storage"),
                            ("demo:backpack", "nested_storage"), ("ae2:cell", "storage_network")]:
            old = dict(stack(), id=name)
            make(self.left, 3465, chunk(contents=[old]))
            self.set_target({"id": name, "Slot": 0, "count": 7})
            row = self.result()["rows"][0]
            self.assertEqual(row["status"], "unverified")
            self.assertIn(issue, row["flags"])
        data = target(pick(True))
        data["block_entities"].append({"id": "ae2:drive", "x": 1, "y": 0, "z": 0})
        make(self.right, 3955, data)
        self.assertEqual(self.result()["target"]["gaps"]["storage_network"], 1)

    def test_malformed_name_is_not_a_match(self):
        item = pick(True)
        item["components"]["minecraft:custom_name"] = "{broken"
        self.set_target(item)
        self.assertIn("malformed_fields", self.result()["rows"][0]["flags"])

    def test_unconverted_chunk_or_damaged_file_not_a_loss(self):
        make(self.right, 3955, chunk(contents=[pick()]))
        self.assertEqual(self.result()["rows"][0]["flags"], ["old_chunk"])
        (self.right / "region/r.0.0.mca").write_bytes(b"x")
        report = self.result()
        self.assertIn("chunk_not_read", report["rows"][0]["flags"])
        self.assertEqual(report["totals"]["changed"], 0)
        self.assertEqual(report["target"]["gaps"]["region_issues"], 1)

    def test_conflict_does_not_double_player_or_affect_ender(self):
        for path in (self.left, self.right):
            make(path, 3465, chunk(), Player=player(5))
        (self.right / "playerdata").mkdir()
        (self.right / f"playerdata/{PERSON}.dat").write_bytes(gzip.compress(root(player(17))))
        rows = self.result()["rows"]
        self.assertEqual({r["group"]: r["status"] for r in rows},
                         {"container": "aligned", "Inventory": "unverified", "EnderItems": "aligned"})

    def test_redaction_and_html_escaping(self):
        private = self.cli("--local", "--format", "html")
        self.assertNotIn(NAME, private)
        self.assertIn("Secret&lt;/script&gt;", private)
        for raw in (self.cli(), self.cli("--format", "html")):
            for secret in ["Secret", "privateKey", "私人存档一", "minecraft:diamond_pickaxe",
                           "recordSha256", "actorSha256", "minecraft:overworld", "position"]:
                self.assertNotIn(secret, raw)
        self.assertEqual(html(json.loads(self.cli())), self.cli("--format", "html").strip())

    def test_unverified_only_and_missing_hints_guide_user(self):
        make(self.right, 3955, target())
        missing_page = html(self.result())
        self.assertIn("正常加工消耗或移位", missing_page)
        self.assertIn("从未用新版打开过的原始旧档", missing_page)
        self.assertIn("磁盘无差异不代表关服正常", missing_page)
        make(self.right, 3955, chunk(contents=[pick()]))
        notice_page = html(self.result())
        self.assertIn("请勿只看磁盘读数", notice_page)
        self.assertIn("logs/latest.log", notice_page)
        self.assertIn("分层概览", notice_page)
        self.assertIn("自然生成战利品表容器", notice_page)
        self.assertNotIn("暂停升级 · ", notice_page)

    def test_denies_wrong_seed_nested_or_invalid_marker(self):
        self.cli("--placeholder-id", "not-an-id", reject=True)
        with self.assertRaises(files.Refused):
            compare(self.left, self.left / "region")
        make(self.right, 3955, target(pick(True)), seed=21)
        self.cli(reject=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
