"""p252: A/B test for the 1.21.1 ItemStack NBT shim.

probe.jar is compiled against 1.20.1 intermediary, so it calls method_7948/7969/7985 exactly like
an old mod. Run A: probe only -> expect NoSuchMethodError. Run B: probe + shim -> expect OK with a
working CompoundTag roundtrip.
"""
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


def jar_dir(src: Path, meta: dict[str, Path], out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w") as z:
        for f in sorted(src.rglob("*.class")):
            z.write(f, f.relative_to(src).as_posix())
        for name, path in meta.items():
            z.write(path, name)
    return out


def compile_mod(sources: list[Path], cp: list[Path], out_dir: Path, release: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(JAVA_HOME / "bin" / "javac.exe"), "--release", release, "-proc:none",
           "-cp", os.pathsep.join(str(p) for p in cp), "-d", str(out_dir)] + [str(s) for s in sources]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        print(r.stdout, r.stderr)
        raise SystemExit(1)


def link(src: Path, dst: Path) -> None:
    if dst.exists():
        return
    subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], check=True, capture_output=True)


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
    found = None
    try:
        for _ in range(90):
            time.sleep(2)
            text = latest.read_text(encoding="utf-8", errors="replace") if latest.exists() else ""
            for line in text.splitlines():
                if "P251PROBE" in line:
                    found = line
                    break
            if found:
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
    return {"tag": tag, "line": found, "exited": proc.poll() is not None}


def main() -> int:
    # build once
    mixin_jar = next((ROOT / "work" / "instances" / "fabric-1.21.1-server" / "libraries" /
                      "net" / "fabricmc" / "sponge-mixin").rglob("*.jar"))
    loader_jar = next((ROOT / "work" / "instances" / "fabric-1.21.1-server" / "libraries" /
                       "net" / "fabricmc" / "fabric-loader").rglob("*.jar"))
    build = ROOT / "work" / "tmp" / "p252-build"

    shim_cp = [ROOT / "work/cb/data/jars/client-1.21.1-intermediary.jar", mixin_jar]
    compile_mod([RUN / "shim/src/shim/mixin/NbtShimMixin.java"], shim_cp, build / "shim", "21")
    shim_jar = jar_dir(build / "shim", {
        "fabric.mod.json": RUN / "shim/fabric.mod.json",
        "shim.mixins.json": RUN / "shim/shim.mixins.json",
    }, build / "mcbridge-nbt-shim.jar")

    probe_cp = [ROOT / "work/cb/data/jars/client-1.20.1-intermediary.jar", loader_jar]
    compile_mod([RUN / "probe/src/probe/ProbeClient.java"], probe_cp, build / "probe", "17")
    probe_jar = jar_dir(build / "probe", {
        "fabric.mod.json": RUN / "probe/fabric.mod.json",
    }, build / "p251probe.jar")

    GAME.mkdir(parents=True, exist_ok=True)
    for sub in ("assets", "libraries", "versions"):
        link(BASE / sub, GAME / sub)

    result = {"A_without_shim": launch([probe_jar], "A"), "B_with_shim": launch([probe_jar, shim_jar], "B")}
    for k, v in result.items():
        print(k, "->", v["line"])
    (RUN / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if (result["A_without_shim"]["line"] or "").find("FAIL") >= 0 and (
        result["B_with_shim"]["line"] or "").find("OK") >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
