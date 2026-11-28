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


def _oda(src: Path, out_dir: Path, exe: str) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        in_dir, tmp_out = Path(tmp) / "in", Path(tmp) / "out"
        in_dir.mkdir()
        tmp_out.mkdir()
        shutil.copy2(src, in_dir / src.name)
        # args: input folder, output folder, output version, type, recurse, audit, filter
        cmd = [exe, str(in_dir), str(tmp_out), "ACAD2018", "DXF", "0", "1", "*.DWG"]
        xvfb = shutil.which("xvfb-run")
        if xvfb and not os.getenv("DISPLAY"):
            cmd = [xvfb, "-a"] + cmd
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            raise ConversionError(f"Converting the DWG took longer than {TIMEOUT_S // 60} minutes.") from exc
        found = sorted(tmp_out.rglob("*.dxf")) + sorted(tmp_out.rglob("*.DXF"))
        if not found or found[0].stat().st_size == 0:
            tail = " ".join((proc.stderr or proc.stdout or "").strip().splitlines()[-3:])
            raise ConversionError("ODA File Converter couldn't convert this DWG" + (f" ({tail})" if tail else ""))
        out = out_dir / (src.stem + ".dxf")
        shutil.move(str(found[0]), out)
        return out


def to_dxf(src: Path, out_dir: Path) -> tuple[Path, str, str]:
    """Returns (dxf path, converter name, converter version)."""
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
    try:
        return libredwg.to_dxf(src, out_dir), "LibreDWG dwg2dxf", ""
    except libredwg.ConversionError as e:
        raise ConversionError(str(oda_error or e)) from e
