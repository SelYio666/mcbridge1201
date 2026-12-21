"""Copy-only recovery of selected nested stacks or quad drawer equipment attributes."""
import argparse
import json
import sys

sys.dont_write_bytecode = True

from migration.recovery import recover


def slot(value):
    coords = tuple(map(int, value.split(",")))
    if len(coords) != 4:
        raise argparse.ArgumentTypeError("需要 X,Y,Z,外槽号")
    return coords


def main():
    parser = argparse.ArgumentParser(description="仅处理同一世界的两个离线备份。默认只预览。")
    parser.add_argument("old", help="1.20.1 旧档目录")
    parser.add_argument("upgraded", help="1.21.1 升级档目录")
    parser.add_argument("--slot", action="append", required=True, type=slot, help="X,Y,Z,外槽号或四格抽屉格号，可重复")
    parser.add_argument("--output", help="全新工作目录，成功后副本在 ready 下")
    parser.add_argument("--confirm", help="核对物品未被移动、取走、替换或修改后填写预览 pin")
    args = parser.parse_args()
    try:
        result = recover(args.old, args.upgraded, args.slot, args.output, args.confirm)
    except (OSError, ValueError, KeyError, IndexError, AttributeError, TypeError, RecursionError) as exc:
        print(json.dumps({"status": "refused", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    sys.exit(main())
