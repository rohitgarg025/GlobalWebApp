"""Quarterly Plan achievement colour bands: one company-wide setting.

Achievement is a whole-number percentage (achieved / planned, rounded). Bands are ranges of
whole percentages that never overlap, from top to bottom:

  Blue    >= 101%        fixed; above plan, needs attention
  Green   min .. 100%    required; upper limit fixed at 100%
  Yellow  min .. (Green min - 1)       optional (4th level)
  Orange  min .. (Yellow min - 1)      optional (5th level, only with Yellow)
  Red     <= (lowest min - 1)          required

Only the lower limits of Green / Yellow / Orange are stored; each band's upper limit is one
below the lower limit of the band above it, so changing one limit adjusts its neighbour.
"""
from __future__ import annotations

import math
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import AppSetting

SETTING_KEY = "quarterly_plan.bands"
BLUE_MIN = 101
GREEN_MAX = 100
MIDDLE = ("green", "yellow", "orange")  # order of the editable bands, top to bottom
DEFAULT = {"green": 75, "yellow": 50}
LABELS = {"blue": "Blue", "green": "Green", "yellow": "Yellow", "orange": "Orange", "red": "Red"}


def validate(mins: dict) -> dict[str, int]:
    """Check and normalise {"green": 75, "yellow": 50, "orange": None}; raise 422 when invalid."""
    out: dict[str, int] = {}
    for key in MIDDLE:
        v = mins.get(key)
        if v is None:
            # a level can only be left out from the bottom: no Orange without Yellow
            for lower in MIDDLE[MIDDLE.index(key) + 1:]:
                if mins.get(lower) is not None:
                    raise HTTPException(422, f"{LABELS[lower]} needs {LABELS[key]}.")
            break
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
            raise HTTPException(422, f"{LABELS[key]}: the lower limit must be a whole number.")
        out[key] = int(v)
    if "green" not in out:
        raise HTTPException(422, "Green is required.")
    top = GREEN_MAX
    for key, v in out.items():
        if v > top:
            raise HTTPException(422, f"{LABELS[key]}: the lower limit must be {top}% or less.")
        top = v - 1
    last = list(out.values())[-1]
    if last < 1:
        raise HTTPException(422, f"{LABELS[list(out)[-1]]}: the lower limit must be at least 1% so Red keeps a range.")
    return out


def expand(mins: dict[str, int]) -> list[dict]:
    """The full band list, top to bottom, with both limits of every band (None = open)."""
    levels = [{"key": "blue", "label": "Blue", "min": BLUE_MIN, "max": None, "editable": False}]
    upper = GREEN_MAX
    for key in MIDDLE:
        if key not in mins:
            break
        levels.append({"key": key, "label": LABELS[key], "min": mins[key], "max": upper, "editable": True})
        upper = mins[key] - 1
    levels.append({"key": "red", "label": "Red", "min": None, "max": upper, "editable": False})
    return levels


def _row(db: Session) -> AppSetting | None:
    return db.get(AppSetting, SETTING_KEY)


def current_mins(db: Session) -> dict[str, int]:
    row = _row(db)
    if row is None:
        return dict(DEFAULT)
    try:
        return validate(row.value or {})
    except HTTPException:
        return dict(DEFAULT)  # a bad stored value never breaks the reports


def get(db: Session) -> dict:
    row = _row(db)
    mins = current_mins(db)
    return {
        "levels": expand(mins),
        "min_levels": 3,
        "max_levels": 5,
        "is_default": row is None,
        "updated_by": row.updated_by if row else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


def save(db: Session, mins: dict, user_name: str | None) -> dict:
    clean = validate(mins)
    row = _row(db)
    if row is None:
        row = AppSetting(key=SETTING_KEY, value=clean)
        db.add(row)
    else:
        row.value = clean
    row.updated_by = user_name
    row.updated_at = datetime.utcnow()
    db.commit()
    return get(db)


def reset(db: Session) -> dict:
    row = _row(db)
    if row is not None:
        db.delete(row)
        db.commit()
    return get(db)


def percent(ratio: float) -> int:
    """Achieved / planned as the whole percentage shown on screen (half rounds up)."""
    return int(math.floor(ratio * 100 + 0.5))


def band_of(ratio: float, mins: dict[str, int]) -> str:
    p = percent(ratio)
    if p >= BLUE_MIN:
        return "blue"
    for key in MIDDLE:
        if key in mins and p >= mins[key]:
            return key
    return "red"
