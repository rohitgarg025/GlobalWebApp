"""DWG input: convert to DXF with LibreDWG's `dwg2dxf` before reading.

Site engineers send DWG files (all of Radisson and Commercial-3 came as DWG). LibreDWG is GPLv3, so it
runs as a separate program (never imported or linked). Use 0.15 or later: 0.13 writes some AC1018
files with no ENTITIES section and cannot decode some AC1032 files; 0.15 read all 49 Commercial-3 and
3 Radisson files. Set BBS_DWG2DXF to the binary if it is not on PATH.

A conversion that comes back (nearly) empty is an error, never an empty BBS."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


class DwgConvertError(RuntimeError):
    pass


ASK_FOR_DXF = ("This DWG could not be read. Please export it from AutoCAD as DXF "
               "(Save As -> AutoCAD 2013 DXF) and upload that.")


def dwg2dxf_binary() -> str | None:
    return os.environ.get("BBS_DWG2DXF") or shutil.which("dwg2dxf")


def dwg_version(path: str | Path) -> str:
    with open(path, "rb") as f:
        return f.read(6).decode("ascii", "replace")


def _entity_count(dxf_path: Path) -> int:
    """Entities in model space, counted from the ENTITIES section without loading the file."""
    n, inside, last = 0, False, None
    with open(dxf_path, "r", errors="replace") as f:
        while True:
            code = f.readline()
            val = f.readline()
            if not code:
                break
            code, val = code.strip(), val.strip()
            if code == "2" and last == ("0", "SECTION") and val == "ENTITIES":
                inside = True
            elif inside and code == "0":
                if val == "ENDSEC":
                    break
                n += 1
            last = (code, val)
    return n


def ensure_dxf(path: str | Path, out_dir: str | Path | None = None, timeout_s: int = 600, min_entities: int = 20) -> str:
    """Return a DXF path for `path`: the file itself if it is DXF, else a converted copy."""
    p = Path(path)
    if p.suffix.lower() == ".dxf":
        return str(p)
    if p.suffix.lower() != ".dwg":
        raise DwgConvertError(f"{p.name}: not a DWG or DXF file")
    exe = dwg2dxf_binary()
    if not exe:
        raise DwgConvertError(f"{p.name}: DWG converter (LibreDWG dwg2dxf) is not installed on the server. " + ASK_FOR_DXF)
    out = Path(out_dir or p.parent) / (p.stem + ".dxf")
    try:
        r = subprocess.run([exe, "-y", "-o", str(out), str(p)], capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as e:
        raise DwgConvertError(f"{p.name}: conversion timed out after {timeout_s}s. " + ASK_FOR_DXF) from e
    if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise DwgConvertError(f"{p.name} ({dwg_version(p)}): dwg2dxf failed: {' | '.join(tail)}. " + ASK_FOR_DXF)
    n = _entity_count(out)
    if n < min_entities:
        raise DwgConvertError(f"{p.name} ({dwg_version(p)}): converted file has only {n} model-space entities "
                              "(the converter lost the drawing). " + ASK_FOR_DXF)
    return str(out)
