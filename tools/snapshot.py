"""Local, offline snapshots. Only create and restore write data, always in a separate directory."""
import argparse
import json
import sys

sys.dont_write_bytecode = True

from migration.snapshot import materialize, plan, verify


def arguments():
    parser = argparse.ArgumentParser(description="为已关闭的实例创建、验证或恢复独立副本。不会启动游戏。")
    modes = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("plan", "只读清点来源并估算所需空间"),
        ("create", "创建快照、旧版对照和试验副本"),
        ("verify", "重新校验快照或尚未开服的恢复件"),
        ("restore", "从快照恢复到另一新目录"),
    ):
        mode = modes.add_parser(command, help=help_text)
        if command in ("plan", "create"):
            mode.add_argument("source", help="已关闭的实例或世界目录")
        mode.add_argument("workspace", help="快照工作目录，创建时需指定尚不存在的路径")
        if command == "restore":
            mode.add_argument("destination", help="尚不存在的恢复工作目录")
        if command == "verify":
            mode.add_argument("--check-source", metavar="DIR", help="额外比对原始目录")
        if command in ("restore", "create"):
            mode.add_argument("--resume", action="store_true", help="续传该任务已校验的中断件")
        if command != "plan":
            mode.add_argument("--expect-sha256", metavar="HEX", help="比对另存的 treeSha256")
    return parser.parse_args()


def main():
    args = arguments()
    try:
        if args.command == "plan":
            result = plan(args.source, args.workspace)
        elif args.command == "verify":
            result = verify(args.workspace, check_source=args.check_source, expect=args.expect_sha256)
        else:
            restore = args.command == "restore"
            src, dest = ((args.workspace, args.destination) if restore else (args.source, args.workspace))
            result = materialize(src, dest, restore=restore, resume=args.resume, expect=args.expect_sha256)
    except (ValueError, OSError, RecursionError, KeyboardInterrupt) as exc:
        print(json.dumps({"state": "refused", "error": str(exc) or "操作中断，请重新校验工作目录"},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
