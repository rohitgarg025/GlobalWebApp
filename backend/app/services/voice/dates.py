"""Turn spoken deadlines ("by Friday", "kal", "end of month", "in 2 weeks") into real dates.

Done in code, not by the LLM, because models are unreliable at calendar arithmetic.
Returns (date, approximate). approximate=True means a human should double-check.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta

WEEKDAYS = {name.lower(): i for i, name in enumerate(calendar.day_name)}           # monday=0
WEEKDAYS.update({name.lower(): i for i, name in enumerate(calendar.day_abbr)})     # mon=0
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _upcoming(today: date, weekday: int) -> date:
    """This coming <weekday>, today included."""
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def _end_of_month(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _explicit(text: str, today: date) -> date | None:
    """'15th december', 'dec 15', '15/12', '2026-12-15'."""
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})\b", text) or \
        re.search(r"\b([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?\b", text)
    if m:
        a, b = m[1], m[2]
        day, mon = (a, b) if a.isdigit() else (b, a)
        if mon in MONTHS:
            try:
                d = date(today.year, MONTHS[mon], int(day))
            except ValueError:
                return None
            return d if d >= today - timedelta(days=30) else d.replace(year=today.year + 1)
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)  # Indian format: day/month
    if m:
        year = int(m[3]) if m[3] else today.year
        year = year + 2000 if year < 100 else year
        try:
            return date(year, int(m[2]), int(m[1]))
        except ValueError:
            return None
    return None


def resolve_deadline(said: str | None, today: date) -> tuple[date | None, bool]:
    if not said:
        return None, False
    t = said.lower().strip()
    t = re.sub(r"^(by|before|on|till|until|tak|se pehle)\s+", "", t)

    if d := _explicit(t, today):
        return d, False
    if re.search(r"\b(today|aaj|eod|end of (the )?day)\b", t):
        return today, False
    if re.search(r"\b(day after tomorrow|parso|parson)\b", t):
        return today + timedelta(days=2), False
    if re.search(r"\b(tomorrow|kal)\b", t):        # 'kal' can mean yesterday, but not for a deadline
        return today + timedelta(days=1), "kal" in t
    if re.search(r"\b(end of (the )?week|eow|this week|weekend)\b", t):
        return _upcoming(today, 4), True           # Friday
    next_monday = today + timedelta(days=7 - today.weekday())
    if re.search(r"\bnext week\b", t):
        return next_monday + timedelta(days=4), True   # Friday of next week
    if re.search(r"\b(end of (the )?month|eom|month end)\b", t):
        return _end_of_month(today), False
    if re.search(r"\bnext month\b", t):
        nxt = _end_of_month(today) + timedelta(days=1)
        return _end_of_month(nxt), True
    m = re.search(r"\b(?:in|within|after)\s+(\d+|[a-z]+)\s+(day|week|month)s?\b", t)
    if m and (n := int(m[1]) if m[1].isdigit() else NUM_WORDS.get(m[1])):
        unit = m[2]
        if unit == "day":
            return today + timedelta(days=n), False
        if unit == "week":
            return today + timedelta(weeks=n), True
        return today + timedelta(days=30 * n), True
    for name, idx in WEEKDAYS.items():
        if re.search(rf"\bnext\s+{name}\b", t):
            # "next Friday" = Friday of next week. Ambiguous in speech, so flagged.
            return next_monday + timedelta(days=idx), True
        if re.search(rf"\b(this\s+)?{name}\b", t):
            d = _upcoming(today, idx)
            return d, d == today   # "by Friday" said on a Friday: today or next week? flag it
    return None, False


def parse_iso(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
