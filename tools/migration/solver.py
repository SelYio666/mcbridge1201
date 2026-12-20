"""Opt-in isolated Fabric metadata resolution. No game, mod entrypoints or network."""
import base64
from html import escape
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from . import files, instance
from .files import Refused

LOADER = "0.16.10"
NAME = "fabric-loader-" + LOADER + ".jar"
SHA = "23557a7d6da3db971a6f9620cb62e7b6e6d1509f5138ebb87529877d2400e568"


def pin(source, target):
    digest = hashlib.sha256()
    with files.reader(source) as stream, target.open("xb") as out:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != SHA:
        raise Refused("Fabric Loader 文件哈希与 0.16.10 不符，未运行 Java")


def parse(text, count):
    lines = text.splitlines()
    label, files_seen, found, disabled, skipped = lines[0].split("\t")
    if label != "counts" or int(files_seen) != count:
        raise Refused("解析文件数量不符")
    report = {"schema": "mcbridge.resolution/1", "files": count, "candidates": int(found),
              "disabled": int(disabled), "skipped": int(skipped), "selected": {},
              "unused": [], "aliases": {}, "status": None,
              "limits": ["client_metadata_only", "no_overrides", "no_launch", "no_world_test"]}
    for line in lines[1:]:
        key, *fields = line.split("\t")
        values = [base64.b64decode(x, validate=True).decode("utf8") for x in fields]
        if report["status"]:
            raise Refused("解析输出顺序异常")
        if key == "chosen":
            name, version, aliases = values
            report["selected"][name] = version
            for alias in filter(None, aliases.split(",")):
                report["aliases"].setdefault(alias, []).append(name)
        elif key == "unused":
            name, version = values
            report["unused"].append({"id": name, "version": version})
        elif key == "blocked":
            report.update(status="blocked", error=values[0][:6000])
        elif key == "resolved":
            report["status"] = "partial" if report["skipped"] or report["disabled"] else "resolved"
        else:
            raise Refused("解析输出格式未知")
    if not report["status"]:
        raise Refused("解析没有完整结束")
    if report["status"] != "blocked":
        expected = {"minecraft": instance.GAME, "fabricloader": LOADER, "java": "21"}
        if any(report["selected"].get(k) != v for k, v in expected.items()):
            raise Refused("实际解析环境与预期版本不符")
    report["checks"] = []
    if "loadsupport" in report["selected"]:
        report["checks"].append("检测到 Load Support。请核对 loadsupport.toml 的 minMemory 和启动器内存上限。")
    if "controlify" in report["selected"]:
        report["checks"].append("检测到 Controlify。首次启动可能停在手柄设置页，请确认是否使用手柄。")
    return report


def verify(draft, audit, jdk, loader, progress):
    if audit["loader"] != LOADER or files.fingerprint(audit) != draft["digest"]:
        raise Refused("仅支持本次生成的 Fabric Loader 0.16.10 草稿")
    folder = files.directory(Path(draft["path"]) / ".minecraft" / "mods")
    jdk = files.directory(jdk)
    java = files.directory(jdk / "bin") / ("java.exe" if os.name == "nt" else "java")
    files.inspect(java)
    if not (jdk / "jmods" / "jdk.compiler.jmod").is_file():
        raise Refused("请选择包含编译器的完整 JDK 21 根目录")
    rows = {row["file"]: row["sha512"] for row in audit["files"]}
    if len(rows) != draft["count"] or any("\n" in n or "\r" in n for n in rows):
        raise Refused("草稿文件列表无效")
    progress("核对草稿及 Fabric Loader 摘要")
    with tempfile.TemporaryDirectory(prefix="mcbridge-resolution-") as tmp:
        lab = Path(tmp)
        pin(loader, lab / NAME)
        inputs = lab / "inputs.lst"
        inputs.write_text("\n".join(sorted(rows)), encoding="utf8")
        jars = lab / "metadata"
        jars.mkdir()
        if {p.name for p in instance.inputs(folder)} != set(rows):
            raise Refused("草稿文件列表已变化，请重新生成")
        for name, expected in rows.items():
            with files.reader(folder / name) as src, (jars / name).open("xb") as out:
                if instance.digest(src, out) != expected:
                    raise Refused("草稿文件摘要不符，已停止")
        probe = Path(__file__).resolve().parents[1] / "ResolveProbe.java"
        (lab / probe.name).write_bytes(probe.read_bytes())
        # Avoid inherited Java command-line injection and unintended classpath entries.
        env = {k: v for k, v in os.environ.items()
               if k.upper() in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "LANG")}
        env["PATH"] = str(java.parent)
        progress("使用 Fabric Loader 解析客户端依赖，不启动游戏")
        cmd = [str(java), "-Xmx768m", "-XX:ActiveProcessorCount=4", "-Duser.language=en",
               "-Dfile.encoding=UTF-8", "-Duser.home="+tmp, "-Djava.io.tmpdir="+tmp, "-cp", NAME,
               "--source", "21", probe.name, "metadata", instance.GAME, LOADER, inputs.name]
        try:
            result = subprocess.run(cmd, cwd=lab, env=env, timeout=120, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise Refused("解析超过 120 秒，未验证") from None
        output = lab / "selection.tsv"
        if result.returncode or not output.is_file() or output.stat().st_size > 8 << 20:
            raise Refused("解析未完成，请核对完整 JDK 21、可用内存和草稿文件")
        report = parse(output.read_text("utf8"), len(rows))
        report["digest"] = draft["digest"]
        return report


def render(report):
    title = {"resolved": "依赖解析通过", "blocked": "依赖解析被阻止",
             "partial": "有文件未参与解析"}[report["status"]]
    notes = ["<li>" + escape(hint) + "</li>" for hint in report["checks"]]
    for row in report["unused"]:
        name = row["id"]
        providers = "、".join(report["aliases"].get(name, []))
        line = f'{name} {row["version"]} 未被选中。'
        if providers:
            line += f"本次由 {providers} 提供同名标识。"
        notes.append("<li>" + escape(line) + "</li>")
    selected = "".join(f"<tr><td>{escape(k)}</td><td>{escape(v)}</td></tr>"
                       for k, v in sorted(report["selected"].items()))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>MCBridge · Fabric 解析</title>
<style>body{{max-width:920px;margin:34px auto;padding:0 5%;color:#153831;font:16px/1.7 system-ui}}
h1{{border-top:5px solid #006652;padding-top:12px}}td{{padding:5px 16px;border-bottom:1px solid #ddd}}
table{{width:100%;table-layout:fixed}}body,td{{overflow-wrap:anywhere}}pre{{white-space:pre-wrap}}</style>
<h1>{title}</h1><p>客户端 1.21.1　·　Fabric Loader 0.16.10　·　Java 21</p>
<p>输入 {report["files"]} 个文件，选中 {len(report["selected"])} 个组件（含内置组件）。
未按 Fabric 识别 {report["skipped"]} 个，环境禁用 {report["disabled"]} 个。</p>
<p>只读取草稿副本的元数据，不应用外部覆盖规则。别名不能证明功能等价。未启动游戏或验证存档。</p>
<ul>{''.join(notes)}</ul><pre>{escape(report.get("error",""))}</pre><table>{selected}</table></html>"""
