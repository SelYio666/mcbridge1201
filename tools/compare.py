"""Read two closed world copies and emit a static inventory difference report."""
import argparse
import json
import sys

sys.dont_write_bytecode = True

from migration.compare import compare
from migration.difference import html
from migration.files import Refused


def main():
    parser = argparse.ArgumentParser(description="离线比对两份独立的世界副本，默认脱敏。")
    parser.add_argument("source", help="升级前的世界副本目录")
    parser.add_argument("target", help="升级后的世界副本目录")
    parser.add_argument("--format", choices=["json", "html"], default="json", help="默认 JSON")
    parser.add_argument("--local", action="store_true", help="显示位置、名称和记录摘要，仅供本机复查")
    parser.add_argument("--placeholder-id", action="append", default=[], help="已确认的占位注册名，可重复")
    args = parser.parse_args()
    try:
        result = compare(args.source, args.target, placeholders=args.placeholder_id, local=args.local)
        text = (html(result) if args.format == "html"
                else json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, RecursionError) as exc:
        error = str(exc) if args.local or isinstance(exc, Refused) and not any(
            mark in str(exc) for mark in ("/", "\\")) else "无法安全读取两份世界。请核对路径、格式和占用状态。"
        print(json.dumps({"status": "refused", "error": error}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        output.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    raise SystemExit(main())
