"""Offline file and world inventory for MCBridge. Emits a JSON report, never edits an instance."""
import argparse
import json
import sys

sys.dont_write_bytecode = True

from migration.mods import ERRORS, compare_mods
from migration.world import scan_world


def main():
    parser = argparse.ArgumentParser(description="只读清点世界和本地 Fabric 目标文件，不启动游戏。")
    commands = parser.add_subparsers(dest="command", required=True)
    world = commands.add_parser("world", help="扫描关闭的 Java 版 1.20.1 或 1.21.1 世界副本")
    world.add_argument("world", help="包含 level.dat 的目录")
    mods = commands.add_parser("mods", help="比较 Fabric 1.20.1 和 1.21.1 两个本地 mods 目录")
    mods.add_argument("source", help="旧版 mods 目录")
    mods.add_argument("target", help="目标 mods 目录")
    mods.add_argument("--source-pack", help="本地 1.20.1 .mrpack，用于核对源文件")
    mods.add_argument("--target-pack", help="本地 1.21.1 .mrpack，用于核对目标文件")
    args = parser.parse_args()
    try:
        if args.command == "world":
            report = scan_world(args.world)
        else:
            report = compare_mods(args.source, args.target, args.source_pack, args.target_pack)
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    except ERRORS as exc:
        print(json.dumps({"status": "refused", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        output.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
