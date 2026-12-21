"""Read-only kiln preflight and comparisons on generated worlds."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from migration import desktop, difference, kiln, preflight
import test_inventory as fixtures
from test_compare import make
from test_rescue import Byte, Short, typed


def machine(modern=False, amounts=(2, 1, 2)):
    stacks = []
    for slot, n in enumerate(amounts):
        if n:
            stack = dict(Slot=Byte(slot), id=kiln.MATERIALS[slot])
            stack.update({"count": n} if modern else {"Count": Byte(n)})
            stacks.append(stack)
    return dict(id=kiln.ID, x=1, y=100, z=0, keepPacked=Byte(0), Items=stacks,
                BurnTime=Short(1153), CookTime=Short(48), CookTimeTotal=Short(200),
                RecipesUsed={"minecraft:glass": 2})


class Kiln(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old, self.new, self.mods = [Path(tmp.name).resolve() / k for k in ("old", "new", "mods")]
        self.mods.mkdir()

    def write(self, modern, block, state=kiln.ID, version=None, seed=19):
        chunk = fixtures.chunk()
        data = 3955 if modern else 3465
        palette = [dict(Name=state, Properties=dict(facing="north", lit="true"))]
        chunk.update(DataVersion=version or data, block_entities=[block] if block else [],
                     sections=[dict(Y=Byte(6), block_states=dict(palette=palette))])
        with patch.object(fixtures, "payload", typed):
            make(self.new if modern else self.old, data, chunk, seed=seed)

    def compare(self, **kw):
        return desktop.compare(self.old, self.new, **kw)

    def test_inventory(self):
        for before, after, delta in [
            ((32, 8, 0), (0, 0, 32), 0),
            ((40, 10, 0), (8, 0, 24), -8),
            ((20, 5, 10), (0, 0, 12), -18),
            ((10, 4, 2), (10, 0, 2), 0),
            ((0, 0, 0), (0, 0, 0), 0),
            ((64, 64, 64), (0, 64, 64), -64),
            ((0, 0, 0), (16, 2, 0), 16),
            ((12, 3, 5), (4, 0, 11), -2),
            ((2, 1, 2), (0, 1, 2), -2),
            ((2, 1, 2), (0, 1, 4), 0),
        ]:
            with self.subTest(before=before, after=after):
                self.write(False, machine(False, before))
                self.write(True, machine(True, after))
                report = self.compare()
                row, = report["kilns"]["rows"]
                self.assertEqual(row["delta"], delta)
                status = "fewer" if delta < 0 else "more" if delta else "same"
                self.assertEqual(report["kilns"]["summary"][status], 1)
                self.assertEqual(row["after"]["coal"], after[1])
                self.assertNotIn("position", row)
                self.assertIn(f"合计变化 {delta:+d}", difference.html(report))
                self.assertEqual(self.compare(local=True)["kilns"]["rows"][0]["position"], [1, 100, 0])

    def test_invalid_layout(self):
        self.write(True, machine(True))

        def bad(name, change):
            rec = machine()
            change(rec)
            self.write(False, rec)
            row, = self.compare()["kilns"]["rows"]
            self.assertIsNone(row["before"], name)
            self.assertIsNone(row["delta"], name)
            self.assertEqual(preflight.scan(self.old, self.mods)["kilns"]["unverified"], 1, name)

        bad("计时类型错", lambda r: r.update(BurnTime=1153))
        bad("进度越界", lambda r: r.update(CookTime=Short(300)))
        bad("负余热", lambda r: r.update(BurnTime=Short(-1)))
        bad("槽位重复", lambda r: r["Items"].append(r["Items"][0]))
        bad("数量为0", lambda r: r["Items"][0].update(Count=Byte(0)))
        bad("数量超64", lambda r: r["Items"][0].update(Count=Byte(65)))
        bad("库存类型异常", lambda r: r.update(Items="stone"))
        bad("额外字段", lambda r: r.update(Extra=Byte(1)))
        bad("不同配方", lambda r: r["Items"][0].update(id="minecraft:stone"))
        bad("额外数据", lambda r: r["Items"][0].update(tag={}))
        bad("出界", lambda r: r["Items"][0].update(Slot=Byte(-1)))

    def test_unpaired(self):
        self.write(False, machine())
        for rec, options in [(None, {}), (machine(True), dict(state="minecraft:stone")),
                             (machine(True), dict(version=3465)), (machine(True), dict(seed="unknown"))]:
            self.write(True, rec, **options)
            self.assertIsNone(self.compare()["kilns"]["rows"][0]["delta"])
        self.write(True, machine(True))
        for marker in (kiln.ID, "minecraft:sand"):
            self.assertIsNone(self.compare(placeholders=[marker])["kilns"]["rows"][0]["delta"])

    def test_local_and_redacted(self):
        self.write(False, machine())
        fixtures.jar(self.mods / "private-name-1.1.0.jar", "emis_kiln", "1.21.1")
        result = preflight.scan(self.old, self.mods, local=True)
        self.assertEqual(result["kilns"]["targetBuild"], "unknown")
        self.assertEqual(result["kilns"]["loaded"], 1)
        location, = result["locations"]
        self.assertEqual(location["priority"], "first")
        self.assertEqual(location["kiln"]["progress"], 48)
        self.assertIn("燃烧剩余 1153", preflight.html(result))
        public = preflight.redact(result)
        self.assertEqual(public, preflight.scan(self.old, self.mods))
        for secret in ("private-name", "position", "1153", "locations"):
            self.assertNotIn(secret, json.dumps(public))
        self.assertIn("无法唯一匹配", preflight.html(public))

    def test_target_identity(self):
        self.write(False, machine())
        fixtures.jar(self.mods / "one.jar", "emis_kiln", "1.21.1")
        hashes = []
        preflight.providers(self.mods, lambda _: None, kiln_files=hashes)
        digest, = hashes
        self.assertEqual(len(digest), 128)
        with patch.dict(kiln.BUILDS, {digest: "1.0.0"}):
            def build():
                return preflight.scan(self.old, self.mods)["kilns"]["targetBuild"]

            self.assertEqual(build(), "1.0.0")
            other = self.mods / "two.jar"
            other.write_bytes(b"broken")
            self.assertEqual(build(), "unknown")
            other.write_bytes((self.mods / "one.jar").read_bytes())
            self.assertEqual(build(), "unknown")
            fixtures.jar(other, "alternate", "1.21.1", provides=["emis_kiln"])
            self.assertEqual(build(), "unknown")


if __name__ == "__main__":
    unittest.main()
