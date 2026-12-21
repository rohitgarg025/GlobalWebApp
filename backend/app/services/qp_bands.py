"""Quarterly Plan achievement colour bands: one company-wide setting.

Achievement is achieved / planned as a percentage with up to 2 decimals (the figure shown on
screen). Bands cover every percentage with no gaps and no overlaps, from top to bottom:

  Blue    > 100%                     fixed; above plan, needs attention
  Green   >= min  to <= 100%         required; upper limit fixed at 100%
  Yellow  >= min  to <  Green min    optional (4th level)
  Orange  >= min  to <  Yellow min   optional (5th level, only with Yellow)
  Red     <  lowest min              required

Only the lower limits of Green / Yellow / Orange are stored (up to 2 decimals). Each band ends
just below the lower limit of the band above it, so 14.5% with Orange from 15% is Red.
"""
from __future__ import annotations

import math
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import AppSetting

SETTING_KEY = "quarterly_plan.bands"
GREEN_MAX = 100
MIDDLE = ("green", "yellow", "orange")  # order of the editable bands, top to bottom
DEFAULT = {"green": 75, "yellow": 50}
LABELS = {"blue": "Blue", "green": "Green", "yellow": "Yellow", "orange": "Orange", "red": "Red"}
DECIMALS = 2


def _num(v: float) -> int | float:
    """75.0 -> 75, 14.5 -> 14.5 (keeps the stored setting and the API tidy)."""
    return int(v) if float(v).is_integer() else float(v)


def validate(mins: dict) -> dict[str, int | float]:
    """Check and normalise {"green": 75, "yellow": 50.5, "orange": None}; raise 422 when invalid."""
    out: dict[str, int | float] = {}
    for key in MIDDLE:
        v = mins.get(key)
        if v is None:
            # a level can only be left out from the bottom: no Orange without Yellow
            for lower in MIDDLE[MIDDLE.index(key) + 1:]:
                if mins.get(lower) is not None:
                    raise HTTPException(422, f"{LABELS[lower]} needs {LABELS[key]}.")
            break
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise HTTPException(422, f"{LABELS[key]}: the lower limit must be a number.")
        if round(v, DECIMALS) != v:
            raise HTTPException(422, f"{LABELS[key]}: use at most {DECIMALS} decimals.")
        out[key] = _num(v)
    if "green" not in out:
        raise HTTPException(422, "Green is required.")
    top, top_label = GREEN_MAX, None
    for key, v in out.items():
        if top_label is None and v > top:
            raise HTTPException(422, f"{LABELS[key]}: the lower limit must be {top}% or less.")
        if top_label is not None and v >= top:
            raise HTTPException(422, f"{LABELS[key]}: the lower limit must be below {top_label}'s ({_num(top)}%).")
        top, top_label = v, LABELS[key]
    if list(out.values())[-1] <= 0:
        raise HTTPException(422, f"{LABELS[list(out)[-1]]}: the lower limit must be above 0% so Red keeps a range.")
    return out


def expand(mins: dict) -> list[dict]:
    """The full band list, top to bottom. min is always inclusive (>=) and max inclusive only
    for Green's 100% (<=); every other max is exclusive (<). None = open."""
    levels = [{"key": "blue", "label": "Blue", "min": GREEN_MAX, "min_incl": False,
               "max": None, "max_incl": False, "editable": False}]
    upper, incl = GREEN_MAX, True
    for key in MIDDLE:
        if key not in mins:
            break
        levels.append({"key": key, "label": LABELS[key], "min": mins[key], "min_incl": True,
                       "max": upper, "max_incl": incl, "editable": True})
        upper, incl = mins[key], False
    levels.append({"key": "red", "label": "Red", "min": None, "min_incl": True,
                   "max": upper, "max_incl": False, "editable": False})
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


def percent(ratio: float) -> float:
    """Achieved / planned as the percentage shown on screen: 2 decimals, half rounds up."""
    return math.floor(ratio * 100 * 10**DECIMALS + 0.5) / 10**DECIMALS


def band_of(ratio: float, mins: dict) -> str:
    p = percent(ratio)
    if p > GREEN_MAX:
        return "blue"
    for key in MIDDLE:
        if key in mins and p >= mins[key]:
            return key
    return "red"
