"""p272: A/B test for the combined compat shim (ItemPredicate.ANY field + ItemStack NBT methods)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = Path(__file__).resolve().parent
BASE = ROOT / "work" / "launcher-e2e"
GAME = ROOT / "work" / "shimtest"
JAVA_HOME = Path(r"C:\Users\27682\Documents\新建文件夹\.toolchain\jdk")
sys.path.insert(0, str(ROOT / "launcher"))
import mclaunch  # noqa: E402


def link(src: Path, dst: Path) -> None:
    if dst.exists():
        return
    subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], check=True, capture_output=True)


def build_probe() -> Path:
    build = ROOT / "work" / "tmp" / "p272-build"
    loader_jar = next((ROOT / "work" / "instances" / "fabric-1.21.1-server" / "libraries" /
                       "net" / "fabricmc" / "fabric-loader").rglob("*.jar"))
    classes = build / "probe"
    if classes.exists():
        shutil.rmtree(classes)
    classes.mkdir(parents=True)
    cmd = [str(JAVA_HOME / "bin" / "javac.exe"), "--release", "17", "-proc:none",
           "-cp", os.pathsep.join([str(ROOT / "work/cb/data/jars/client-1.20.1-intermediary.jar"),
                                   str(loader_jar)]),
           "-d", str(classes), str(RUN / "probe/src/probe/CombinedProbe.java")]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        print(r.stdout, r.stderr)
        raise SystemExit(1)
    out = build / "p272probe.jar"
    with zipfile.ZipFile(out, "w") as z:
        for f in sorted(classes.rglob("*.class")):
            z.write(f, f.relative_to(classes).as_posix())
        z.write(RUN / "probe/fabric.mod.json", "fabric.mod.json")
    return out


def build_shim() -> Path:
    env = dict(os.environ)
    env["JAVA_HOME"] = str(JAVA_HOME)
    mixin_jar = next((ROOT / "work" / "instances" / "fabric-1.21.1-server" / "libraries" /
                      "net" / "fabricmc" / "sponge-mixin").rglob("*.jar"))
    out = ROOT / "work" / "shim" / "mcbridge-compat-shim-0.2.0.jar"
    subprocess.run([sys.executable, str(ROOT / "tools/build_compat_shim.py"),
                    "--stub", str(ROOT / "work/cb/data/jars/client-1.21.1-intermediary.jar"),
                    "--lib", str(mixin_jar), "--out", str(out)],
                   cwd=ROOT, env=env, check=True, capture_output=True)
    return out


def launch(mods: list[Path], tag: str) -> dict:
    moddir = GAME / "mods"
    if moddir.exists():
        shutil.rmtree(moddir)
    moddir.mkdir(parents=True)
    for jar in mods:
        shutil.copy2(jar, moddir / jar.name)
    version = next(d.name for d in (GAME / "versions").glob("fabric-loader-*-1.21.1"))
    cmd, log, _ = mclaunch.build_command(version, GAME, "ProbeUser", "3G")
    log.parent.mkdir(parents=True, exist_ok=True)
    latest = GAME / "logs" / "latest.log"
    latest.unlink(missing_ok=True)
    out = open(log, "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(cmd, cwd=str(GAME), stdout=out, stderr=subprocess.STDOUT)
    lines = []
    try:
        for _ in range(90):
            time.sleep(2)
            text = latest.read_text(encoding="utf-8", errors="replace") if latest.exists() else ""
            lines = [l for l in text.splitlines() if "P272 " in l]
            if len(lines) >= 3:
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        out.close()
    shutil.copy2(latest, RUN / f"{tag}-latest.log")
    return {"tag": tag, "lines": lines}


def main() -> int:
    probe = build_probe()
    shim = build_shim()
    GAME.mkdir(parents=True, exist_ok=True)
    for sub in ("assets", "libraries", "versions"):
        link(BASE / sub, GAME / sub)
    result = {"A_without_shim": launch([probe], "A"), "B_with_shim": launch([probe, shim], "B")}
    for k, v in result.items():
        print(k, "->")
        for line in v["lines"]:
            print("   ", line)
    (RUN / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    a, b = result["A_without_shim"]["lines"], result["B_with_shim"]["lines"]
    ok = (any("NBT FAIL" in l for l in a) and any("ANY FAIL" in l for l in a)
          and any("NBT OK" in l and "value=true" in l for l in b)
          and any("ANY OK nonNull=true" in l for l in b))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
