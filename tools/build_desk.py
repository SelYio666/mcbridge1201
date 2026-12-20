"""Build a double-clickable, offline Windows desktop preview with PyInstaller 6."""
import importlib.metadata
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]


def icon():
    """A small square arch based on the MCBridge wordmark."""
    def block(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    size = 64
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            pixel = (0, 0, 0, 0)
            if 15 <= x <= 62 and 1 <= y <= 48:
                pixel = (120, 201, 166, 255)
            if 1 <= x <= 52 and 11 <= y <= 62:
                pixel = (0, 88, 71, 255)
                if (11 <= x <= 42 and y >= 28) or (15 <= x <= 38 and y >= 24):
                    if not (19 <= x <= 34 and y >= 34):
                        pixel = (236, 255, 244, 255)
            raw.extend(pixel)
    png = (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + block(b"IDAT", zlib.compress(raw)) + block(b"IEND", b""))
    return struct.pack("<HHHBBBBHHII", 0, 1, 1, size, size, 0, 0, 1, 32, len(png), 22) + png


def main():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("Build on 64-bit Windows with Python, Tcl/Tk and PyInstaller 6.")
    prefix = Path(sys.base_prefix)
    pyinstaller = importlib.metadata.distribution("pyinstaller")
    copying = next(pyinstaller.locate_file(f) for f in pyinstaller.files if f.name == "COPYING.txt")
    with tempfile.TemporaryDirectory(prefix="mcb-build-") as tmp:
        image = Path(tmp) / "bridge.ico"
        image.write_bytes(icon())
        command = [sys.executable, "-m", "PyInstaller", "--onefile", "--console",
                   "--hide-console", "hide-early", "--noupx", "--name", "MCBridge-Checkup",
                   "--icon", str(image), "--specpath", tmp, "--workpath", tmp,
                   "--distpath", str(ROOT / "dist"), "--log-level", "WARN"]
        assets = [(ROOT / "LICENSE", "licenses/mcbridge"), (prefix / "LICENSE.txt", "licenses/python"),
                  (copying, "licenses/pyinstaller")]
        for filename in ("desk.js", "desk.css", "example.json", "index.html"):
            assets.append((ROOT / "tools/desk_web" / filename, "desk_web"))
        assets.append((ROOT / "tools/ResolveProbe.java", "."))
        for notice in (prefix / "tcl").glob("*/license.terms"):
            assets.append((notice, "licenses/" + notice.parent.name))
        for source, dest in assets:
            command.extend(["--add-data", str(source) + ";" + dest])
        subprocess.run([*command, str(ROOT / "tools/desk.py")], cwd=ROOT, check=True)
    print(ROOT / "dist/MCBridge-Checkup.exe")


if __name__ == "__main__":
    main()
