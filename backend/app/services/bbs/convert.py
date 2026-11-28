"""DWG → DXF for the BBS module: ODA File Converter (headless, under xvfb-run) first,
LibreDWG's dwg2dxf as the fallback. DXF uploads pass straight through.

ODA File Converter is free but licensed by the Open Design Alliance; the Docker image
downloads it at build time (see backend/Dockerfile).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.services.takeoff import convert as libredwg

TIMEOUT_S = int(os.getenv("BBS_CONVERT_TIMEOUT_S", "300"))

# first six bytes of a DWG file → AutoCAD release
DWG_VERSIONS = {
    "AC1009": "R12", "AC1012": "R13", "AC1014": "R14", "AC1015": "2000", "AC1018": "2004",
    "AC1021": "2007", "AC1024": "2010", "AC1027": "2013", "AC1032": "2018",
}


class ConversionError(Exception):
    pass


def dwg_version(path: Path) -> str | None:
    try:
        with open(path, "rb") as f:
            tag = f.read(6).decode("ascii", "replace")
    except OSError:
        return None
    return DWG_VERSIONS.get(tag, tag if tag.startswith("AC") else None)


def oda_executable() -> str | None:
    return os.getenv("ODA_CONVERTER") or shutil.which("ODAFileConverter")


def oda_version() -> str:
    """From ODA_CONVERTER_VERSION, or the version the Docker build recorded."""
    v = os.getenv("ODA_CONVERTER_VERSION")
    if v:
        return v
    try:
        return Path("/etc/oda-version").read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def _run_oda(exe: str, in_dir: Path, out_dir: Path, out_type: str, pattern: str):
    """ODA File Converter on every file in `in_dir` matching `pattern` (headless under xvfb-run)."""
    cmd = [exe, str(in_dir), str(out_dir), "ACAD2018", out_type, "0", "1", pattern]
    xvfb = shutil.which("xvfb-run")
    if xvfb and not os.getenv("DISPLAY"):
        cmd = [xvfb, "-a"] + cmd
    env = {**os.environ, "QT_QPA_PLATFORM": os.getenv("QT_QPA_PLATFORM", "xcb"),
           "XDG_RUNTIME_DIR": str(in_dir.parent), "LANG": os.getenv("LANG", "C.UTF-8")}
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, env=env)
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(f"Converting the DWG took longer than {TIMEOUT_S // 60} minutes.") from exc


def _tail(proc) -> str:
    lines = [ln for ln in (proc.stderr or proc.stdout or "").strip().splitlines()
             if "locale" not in ln.lower() and ln.strip()]
    return " ".join(lines[-3:])


def _oda(src: Path, out_dir: Path, exe: str) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        in_dir, tmp_out = Path(tmp) / "in", Path(tmp) / "out"
        in_dir.mkdir()
        tmp_out.mkdir()
        # a plain name: ODA is given a folder and a filter, never the user's file name
        shutil.copy2(src, in_dir / "drawing.dwg")
        proc = _run_oda(exe, in_dir, tmp_out, "DXF", "*.DWG")
        found = sorted(tmp_out.rglob("*.dxf")) + sorted(tmp_out.rglob("*.DXF"))
        if not found or found[0].stat().st_size == 0:
            tail = _tail(proc)
            raise ConversionError("ODA File Converter couldn't convert this DWG" + (f" ({tail})" if tail else ""))
        out = out_dir / (src.stem + ".dxf")
        shutil.move(str(found[0]), out)
        return out


def to_dxf(src: Path, out_dir: Path, notes: list[str] | None = None) -> tuple[Path, str, str]:
    """Returns (dxf path, converter name, converter version). When ODA fails and LibreDWG is used
    instead, ODA's reason is appended to `notes`."""
    suffix = src.suffix.lower()
    if suffix == ".dxf":
        return src, "none", ""
    if suffix != ".dwg":
        raise ConversionError("Only .dwg (or .dxf) drawings can be read.")
    exe = oda_executable()
    oda_error = None
    if exe:
        try:
            return _oda(src, out_dir, exe), "ODAFileConverter", oda_version()
        except ConversionError as e:
            oda_error = e
            if notes is not None:
                notes.append(f"ODA File Converter failed ({e}); LibreDWG was used instead, which reads newer "
                             "AutoCAD files less reliably.")
    try:
        return libredwg.to_dxf(src, out_dir), "LibreDWG dwg2dxf", ""
    except libredwg.ConversionError as e:
        raise ConversionError(str(oda_error or e)) from e


def self_test() -> int:
    """Docker build check: a real DXF → DWG → DXF round trip through ODA File Converter."""
    import ezdxf

    exe = oda_executable()
    if not exe:
        print("ODA self-test: ODAFileConverter not found on PATH")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "in").mkdir()
        (t / "dwg").mkdir()
        doc = ezdxf.new()
        doc.modelspace().add_text("16#@200 C/C", dxfattribs={"insert": (0, 0), "height": 100})
        doc.saveas(t / "in" / "test.dxf")
        proc = _run_oda(exe, t / "in", t / "dwg", "DWG", "*.DXF")
        dwg = next(iter((t / "dwg").glob("*.dwg")), None)
        if dwg is None:
            print("ODA self-test: DXF → DWG failed:", _tail(proc))
            return 1
        notes: list[str] = []
        out, name, version = to_dxf(dwg, t, notes)
        texts = [e.dxf.text for e in ezdxf.readfile(out).modelspace().query("TEXT")]
        if name != "ODAFileConverter" or texts != ["16#@200 C/C"]:
            print("ODA self-test: DWG → DXF failed:", name, notes, texts)
            return 1
    print(f"ODA self-test passed (ODA File Converter {version})")
    return 0


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["--self-test"]:
        raise SystemExit(self_test())
    print("usage: python -m app.services.bbs.convert --self-test")
