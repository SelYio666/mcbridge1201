"""Offline upgrade warning for one closed 1.20.1 world and target Fabric mods."""
import argparse
import json
import sys

from migration import mods, preflight
from migration.files import Refused


def main():
    parser = argparse.ArgumentParser(description="读取 1.20.1 旧世界，对照 1.21.1 Fabric 目标 mods 目录。")
    parser.add_argument("world")
    parser.add_argument("mods")
    parser.add_argument("--format", choices=("json", "html"), default="json")
    parser.add_argument("--local", action="store_true", help="含坐标、具体物品和角色摘要，请勿公开")
    args = parser.parse_args()
    try:
        result = preflight.scan(args.world, args.mods, local=args.local)
    except mods.ERRORS as exc:
        message = str(exc) if isinstance(exc, Refused) and not any(
            mark in str(exc) for mark in ("/", "\\")) else "读取失败，请检查世界和目标模组目录。"
        print(json.dumps({"error": message}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(preflight.html(result) if args.format == "html" else
          json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        output.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    sys.exit(main())
