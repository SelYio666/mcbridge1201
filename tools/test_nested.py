"""Closed-world fixtures for explicitly supported item inventories."""
import json
from pathlib import Path
import tempfile
import unittest

from migration import nested, preflight, difference
from migration.compare import compare
from test_compare import make, target, pick
from test_inventory import chunk, stack, jar


def box(items, modern=False):
    name = "minecraft:blue_shulker_box"
    if modern:
        return {"Slot": 0, "id": name, "count": 1,
                "components": {"minecraft:container": [
                    {"slot": obj["Slot"], "item": {k: v for k, v in obj.items() if k != "Slot"}}
                    for obj in items]}}
    return {"Slot": 0, "id": name, "Count": 1,
            "tag": {"BlockEntityTag": {"id": "minecraft:shulker_box", "Items": items}}}


def bag():
    rows = [dict(stack(0, i), id="minecraft:air") for i in range(27)]
    rows[5] = dict(stack(3, 5), id="demo:amber")
    return dict(stack(1), id="travelersbackpack:standard",
                tag={"Tier": 0, "StorageSlots": 27, "Inventory": {"Size": 27, "Items": rows}})


class NestedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.old, self.new, self.mods = root/"old", root/"new", root/"mods"
        self.mods.mkdir()

    def test_missing_bag_warns_even_when_direct_changes_are_zero(self):
        make(self.old, 3465, chunk(contents=[bag()]))
        make(self.new, 3955, target())
        result = compare(self.old, self.new)
        self.assertEqual(result["totals"]["changed"], 0)
        self.assertEqual(result["totals"]["unverified"], 1)
        self.assertEqual(result["missingSlots"], {"total": 1, "nested": 1, "possibleMoves": 0})
        row, = result["rows"]
        self.assertTrue(row["missingAtSlot"])
        self.assertIn("暂停升级", row["action"])
        page = difference.html(result)
        self.assertIn('href="#G0001-s0"', page)
        self.assertLess(page.index("原槽未见物品"), page.index("内层主仓"))
        self.assertNotIn("travelersbackpack", page)
        self.assertNotIn("demo:amber", json.dumps(result))
        self.assertEqual(result["missingSlots"], compare(self.old, self.new, local=True)["missingSlots"])
        held = compare(self.old, self.new, placeholders=["travelersbackpack:standard"])
        self.assertEqual(held["missingSlots"]["total"], 0)

    def test_present_container_and_unknown_inner_do_not_mean_empty_slot(self):
        make(self.old, 3465, chunk(contents=[bag()]))
        make(self.new, 3955, target(dict(id="travelersbackpack:standard", Slot=0, count=1)))
        report = compare(self.old, self.new)
        self.assertEqual(report["missingSlots"]["total"], 0)
        self.assertNotIn("原槽未见物品", difference.html(report))
        self.assertEqual(report["innerRisk"], {"unread": 1, "empty": 0})
        self.assertIn("外层仍在，目标主仓未读出", difference.html(report))
        self.assertNotIn("目标主仓为空", difference.html(report))

    def test_confirmed_empty_inner_and_unread_are_separate(self):
        make(self.old, 3465, chunk(contents=[box([stack(9)])]))
        make(self.new, 3955, target(box([], True)))
        report = compare(self.old, self.new)
        self.assertEqual(report["innerRisk"], {"unread": 0, "empty": 1})
        self.assertIn("来源主仓有 1 堆物品，目标主仓为空", difference.html(report))
        self.assertNotIn("目标主仓未读出", difference.html(report))
        for other in (box([], True), dict(box([], True), components={})):
            make(self.old, 3465, chunk(contents=[box([])]))
            make(self.new, 3955, target(other))
            self.assertFalse(any(compare(self.old, self.new)["innerRisk"].values()))

    def test_unpaired_and_placeholder_bags_are_not_paired_inner_risks(self):
        make(self.old, 3465, chunk(contents=[bag()]))
        for obj in (box([], True), dict(id="travelersbackpack:standard", Slot=0, count=1)):
            make(self.new, 3955, target(obj))
            markers = [obj["id"]] if obj["id"] == bag()["id"] else []
            result = compare(self.old, self.new, placeholders=markers)
            self.assertFalse(any(result["innerRisk"].values()))

    def test_empty_requires_an_explicit_valid_list(self):
        self.assertEqual(nested.read(box([]), 3465, set())["items"], [])
        for obj in (box([stack(), stack()]), box([stack(1, 27)]), box([stack(0)]),
                    box([{"id": "demo:stone", "Slot": 0}]), dict(box([]), Count=2),
                    dict(box([]), tag={}), dict(box([]), components={})):
            self.assertEqual(nested.read(obj, 3465, set())["state"], "unknown")

    def test_legacy_air_is_only_padding_and_every_slot_is_required(self):
        self.assertEqual(len(nested.read(bag(), 3465, set())["items"]), 1)
        for kind in ("short", "duplicate", "nonzero", "zero", "hidden", "wrong_size"):
            obj = bag()
            items = obj["tag"]["Inventory"]["Items"]
            if kind == "short":
                items.pop()
            elif kind == "duplicate":
                items[1]["Slot"] = 0
            elif kind == "nonzero":
                items[1]["Count"] = 1
            elif kind == "hidden":
                items[1]["tag"] = {"unknown": 1}
            elif kind == "wrong_size":
                obj["tag"]["StorageSlots"] = 54
            else:
                items[5]["Count"] = 0
            self.assertEqual(nested.read(obj, 3465, set())["state"], "unknown", kind)

    def test_depth_limit_never_turns_unread_into_empty(self):
        obj = stack(1)
        for _ in range(4):
            obj = box([obj])
        make(self.old, 3465, chunk(contents=[obj]))
        report = preflight.scan(self.old, self.mods, local=True)
        self.assertEqual(report["inner"]["unresolved"], 1)
        self.assertTrue(report["incomplete"])
        self.assertIn("depth_limit", json.dumps(report["locations"]))

    def test_nested_only_gap_propagates_without_exposing_names(self):
        inner = bag()
        inner["Slot"] = 9
        make(self.old, 3465, chunk(contents=[box([inner])]))
        jar(self.mods/"bag.jar", "travelersbackpack", "1.21.1")
        public = preflight.scan(self.old, self.mods)
        private = preflight.scan(self.old, self.mods, local=True)
        self.assertEqual(public, preflight.redact(private))
        self.assertEqual(public["totals"]["absent"], 1)
        row, = [r for r in public["rows"] if r["namespace"] == "demo"]
        self.assertEqual((row["stacks"], row["innerStacks"], row["innerUnits"]), (0, 1, 3))
        self.assertEqual(private["locations"][0]["priority"], "first")
        self.assertNotIn("amber", json.dumps(public)+preflight.html(public))
        self.assertIn("demo:amber", preflight.html(private))
        self.assertIn("0 → 9 → 5", preflight.html(private))

    def test_hidden_text_and_nonstandard_box(self):
        make(self.old, 3465, chunk(contents=[box([pick()])]))
        private = preflight.scan(self.old, self.mods, local=True)
        self.assertNotIn("<script>", preflight.html(private))
        self.assertNotIn("Secret", json.dumps(preflight.redact(private)))
        obj = dict(box([stack(1)]), id="demo:blue_shulker_box")
        self.assertIsNone(nested.read(obj, 3465, set()))

    def test_inner_field_change_but_outer_stays_unverified(self):
        make(self.old, 3465, chunk(contents=[box([pick()])]))
        item = pick(True)
        del item["components"]["minecraft:enchantments"]
        make(self.new, 3955, target(box([item], True)))
        report = compare(self.old, self.new)
        row, = report["rows"]
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(row["inner"]["state"], "changed")
        self.assertEqual(row["inner"]["rows"][0]["changes"], ["enchants"])
        self.assertNotIn("Secret", json.dumps(report)+difference.html(report))
        self.assertIn("附魔", difference.html(report))
        self.assertFalse(report["coverage"]["sourceStacks"]["checked"])

    def test_unverified_storage_does_not_look_empty(self):
        make(self.old, 3465, chunk(contents=[box([stack(1)])]))
        make(self.new, 3955, target(dict(box([], True), components={})))
        report = compare(self.old, self.new)
        self.assertEqual(report["rows"][0]["inner"]["state"], "unknown")
        self.assertEqual(report["rows"][0]["inner"]["rows"], [])

    def test_modern_bag_shapes_and_conflicting_legacy_fields(self):
        for case, obj, expected in fixtures():
            result = nested.read(obj, 3955, set())
            self.assertEqual(result["state"], expected, case)
            if expected != "read":
                self.assertNotIn("items", result)
            else:
                self.assertEqual(len(result["items"]), int(case == "modern"))

    def test_old_custom_data_never_merged_or_shown_as_verified(self):
        make(self.old, 3465, chunk(contents=[bag()]))
        for _, obj, state in fixtures()[:4]:
            make(self.new, 3955, target(obj))
            report = compare(self.old, self.new)
            row, = report["rows"]
            self.assertEqual(row["inner"]["target"], state)
            self.assertEqual(report["legacyConflicts"], int(state != "read"))
            if state != "read":
                self.assertEqual(row["inner"]["rows"], [])
                self.assertIn("暂停升级", difference.html(report))
                self.assertNotIn("demo:amber", json.dumps(report))

    def records(self, obj, *, local=False, wrap=False):
        left = bag()
        if wrap:
            left["Slot"] = obj["Slot"] = 9
            left, obj = box([left]), box([obj], True)
        make(self.old, 3465, chunk(contents=[left]))
        make(self.new, 3955, target(obj))
        report = compare(self.old, self.new, local=local)
        row, = report["rows"]
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(report["legacyConflicts"], 1)
        self.assertIn("暂停升级", row["action"])
        result, = row["backpackRecords"]
        return report, result

    def test_legacy_inventory_is_visible_but_current_field_is_absent(self):
        report, record = self.records(fixtures()[1][1])
        self.assertEqual((record["legacy"], record["current"]), (1, None))
        self.assertEqual(record["rows"][0]["legacy"], {"count": 23})
        self.assertIn("未见新版字段", difference.html(report))
        self.assertNotIn("diamond", json.dumps(report)+difference.html(report))

    def test_dual_disjoint_does_not_cancel_a_warning(self):
        report, record = self.records(fixtures()[2][1])
        self.assertEqual(record["overlap"], 0)
        self.assertEqual(report["conflictingSlots"], 0)
        self.assertEqual([r["slot"] for r in record["rows"]], [0, 5])
        self.assertIn("槽位不重叠", difference.html(report))

    def test_same_slot_detects_both_changes_and_redacts(self):
        obj = fixtures()[2][1]
        rows = obj["components"][nested.MAIN]
        rows[0]["item"], rows[5]["item"] = rows[5]["item"], {}
        public, record = self.records(obj)
        self.assertEqual(public["conflictingSlots"], 1)
        self.assertEqual(record["rows"][0]["changes"], ["id", "count"])
        self.assertNotIn("demo:amber", difference.html(public)+json.dumps(public))
        private, rec = self.records(obj, local=True)
        self.assertEqual(rec["rows"][0]["current"]["id"], "demo:amber")
        self.assertIn("minecraft:diamond", difference.html(private))
        self.assertIn("同格不同", difference.html(public))

    def test_local_evidence_has_stable_custom_field_order(self):
        obj = fixtures()[2][1]
        report, _ = self.records(obj, local=True)
        for side in ("before", "after"):
            custom = report["rows"][0][side]["fields"]["custom"]
            self.assertGreater(len(custom), 1)
            self.assertEqual(list(custom), sorted(custom))

    def test_matching_id_count_still_unverified(self):
        obj = fixtures()[2][1]
        rows = obj["components"][nested.MAIN]
        rows[5]["item"] = {}
        rows[0]["item"] = {"id": "minecraft:diamond", "count": 23}
        report, record = self.records(obj)
        self.assertEqual((record["overlap"], report["conflictingSlots"]), (1, 0))
        self.assertEqual(record["rows"][0]["changes"], [])
        self.assertEqual(report["inner"]["unknown"], 1)

    def test_explicit_current_empty_separate_from_missing(self):
        obj = fixtures()[2][1]
        obj["components"][nested.MAIN][5]["item"] = {}
        report, rec = self.records(obj)
        self.assertEqual((rec["legacy"], rec["current"]), (1, 0))
        self.assertIn("新版主仓记录为空", difference.html(report))

    def test_malformed_either_side_keeps_other_readings(self):
        for bad in ("legacy", "current"):
            obj = fixtures()[2][1]
            if bad == "legacy":
                obj["components"]["minecraft:custom_data"]["Inventory"]["Items"].pop()
            else:
                obj["components"][nested.MAIN][5]["slot"] = 6
            report, rec = self.records(obj)
            self.assertIsNone(rec[bad])
            self.assertIsNone(rec["overlap"])
            self.assertEqual(len(rec["rows"]), 1)
            self.assertIn("无法解码", difference.html(report))

    def test_nested_record_triggers_top_level_warning(self):
        report, rec = self.records(fixtures()[2][1], wrap=True)
        self.assertEqual(rec["path"], [0, 9])
        self.assertIn("0 → 9", difference.html(report))

    def test_unpaired_target_still_reports_bag_without_inferring_source(self):
        make(self.old, 3465, dict(chunk(), block_entities=[]))
        make(self.new, 3955, target(fixtures()[2][1]))
        report = compare(self.old, self.new)
        row, = [r for r in report["rows"] if "source_not_found" in r["flags"]]
        self.assertIsNone(row["slot"])
        self.assertEqual(row["backpackRecords"][0]["path"], [0])
        self.assertEqual(row["status"], "unverified")

    def test_track_transfer_to_box_and_back(self):
        make(self.old, 3465, chunk(contents=[box([]), pick()]))
        make(self.new, 3955, target(box([dict(pick(True), Slot=1)], True)))
        for source, dest, start, end in [(self.old, self.new, [4], [0, 1]), (self.new, self.old, [0, 1], [4])]:
            report = compare(source, dest)
            move, = report["possibleMoves"]
            self.assertEqual((move["source"]["path"], move["target"]["path"]), (start, end))
            self.assertIn("0 → 1", difference.html(report))
            self.assertEqual(report["inner"]["changed"], 1)
            self.assertEqual(report["totals"]["unverified"], 1)
            self.assertEqual(compare(source, dest, placeholders=[box([])["id"]])["possibleMoves"], [])

    def test_unresolved_backpack_is_not_a_destination(self):
        old = bag()
        old["tag"]["Inventory"]["Items"][5] = dict(stack(0, 5), id="minecraft:air")
        make(self.old, 3465, chunk(contents=[old, dict(stack(3, 2), id="demo:amber")]))
        for name, obj, state in fixtures()[:3]:
            make(self.new, 3955, target(obj))
            report = compare(self.old, self.new)
            self.assertEqual(len(report["possibleMoves"]), int(name == "modern"), name)
            self.assertEqual(report["legacyConflicts"], int(state != "read"))

    def test_balance_split_inside_box_does_not_count_box(self):
        make(self.old, 3465, chunk(contents=[box([]), stack(17, 2)]))
        make(self.new, 3465, chunk(contents=[box([stack(5, 3)]), stack(12, 2)]))
        row, = compare(self.old, self.new, local=True)["quantityBalance"]["rows"]
        self.assertEqual((row["id"], row["delta"], row["status"]), ("minecraft:diamond", 0, "repacked"))
        self.assertEqual(row["samples"][0]["path"], [0, 3])

    def test_balance_excludes_both_sides_of_conflicting_storage(self):
        report, _ = self.records(fixtures()[2][1])
        balance = report["quantityBalance"]
        self.assertEqual((balance["state"], balance["excludedSlots"], balance["rows"]), ("no_data", 1, []))
        self.assertIn("暂停升级", difference.html(report))

    def test_two_nested_records_count_one_outer_slot(self):
        b1, b2 = fixtures()[2][1], fixtures()[1][1]
        b2["Slot"] = 1
        make(self.old, 3465, chunk(contents=[stack(1)]))
        make(self.new, 3955, target(box([b1, b2], True)))
        report = compare(self.old, self.new)
        self.assertEqual(report["legacyConflicts"], 1)
        self.assertEqual([r["path"] for r in report["rows"][0]["backpackRecords"]], [[0, 0], [0, 1]])

    def test_same_and_removed_inner_stacks_and_placeholders(self):
        make(self.old, 3465, chunk(contents=[box([pick()])]))
        for items, expected in [([pick(True)], "aligned"), ([], "changed")]:
            make(self.new, 3955, target(box(items, True)))
            r = compare(self.old, self.new)
            self.assertEqual(r["rows"][0]["inner"]["state"], expected)
        make(self.new, 3955, target(box([dict(pick(True), id="demo:sealed")], True)))
        r = compare(self.old, self.new, placeholders=["demo:sealed"])
        self.assertEqual(r["rows"][0]["inner"]["state"], "unknown")


def fixtures():
    def new_container(size):
        return [{"slot": i, "item": {}} for i in range(size)]

    def new_legacy_items(size):
        items = [{"Slot": i, "id": "minecraft:air", "Count": 0} for i in range(size)]
        items[0] = {"Slot": 0, "id": "minecraft:diamond", "Count": 23}
        return items

    def legacy_data(size):
        return {
            "StorageSlots": size,
            "Tier": 0,
            "Inventory": {"Size": size, "Items": new_legacy_items(size)},
        }

    def stack_with(container, storage_slots, legacy=None):
        components = {
            "travelersbackpack:storage_slots": storage_slots,
            "travelersbackpack:backpack_container": container,
        }
        if legacy is not None:
            components["minecraft:custom_data"] = legacy
        return {
            "id": "travelersbackpack:standard",
            "Slot": 0,
            "count": 1,
            "components": components,
        }

    def amber_container():
        container = new_container(27)
        container[5] = {"slot": 5, "item": {"id": "demo:amber", "count": 3}}
        return container

    modern = stack_with(amber_container(), 27)

    legacy = {
        "id": "travelersbackpack:standard",
        "Slot": 0,
        "count": 1,
        "components": {"minecraft:custom_data": legacy_data(27)},
    }

    dual = stack_with(amber_container(), 27, legacy_data(27))

    empty = stack_with(new_container(27), 27)

    short = stack_with(new_container(26), 27)

    collision_container = new_container(27)
    collision_container[6] = {"slot": 5, "item": {}}
    collision = stack_with(collision_container, 27)

    sized = stack_with(new_container(27), 54)

    bad_container = new_container(27)
    bad_container[5] = {"slot": 5, "item": {"id": "demo:amber"}}
    bad = stack_with(bad_container, 27)

    return [
        ("modern", modern, "read"),
        ("legacy", legacy, "legacy_only"),
        ("dual", dual, "dual"),
        ("empty", empty, "read"),
        ("short", short, "unknown"),
        ("collision", collision, "unknown"),
        ("size", sized, "unknown"),
        ("bad", bad, "unknown"),
    ]


if __name__ == "__main__":
    unittest.main(verbosity=2)
