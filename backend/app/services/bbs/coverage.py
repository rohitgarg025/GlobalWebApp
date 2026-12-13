"""Coverage: which bar callouts of the drawing were taken off, and which were not.

Specialised readers that report where they read a bar set (raft extras, any-member reader) are
matched callout by callout; readers that work from tables or legends (column schedules, the raft
mesh legend, the CODE table) cover their sheet as a whole. Callouts on sheets that nothing read are
all listed as not taken off."""
from __future__ import annotations

from .dxf.details import bar_callouts, match

READER = {
    "beam_detail": ("beams", "Beams"), "slab_rf": ("slab", "Slabs"), "column_schedule": ("columns", "Column schedule"),
    "raft_mesh": ("raft", "Raft mesh (geometry + legend)"), "raft_bottom_extra": ("raft", "Raft extras / coded zones"),
    "raft_top_extra": ("raft", "Raft extras"),
    "raft_face": ("raft", "Raft per face and direction (code)"), "footing_detail": ("footings", "Footings"),
    "raft_section": ("others", "Any member"), "wall_detail": ("others", "Any member"),
    "pedestal_detail": ("others", "Any member"), "other": ("others", "Any member"),
}
PLANS = {"framing_plan", "column_layout", "foundation_layout"}


def build_coverage(sheets, selected_ids: set[str], indexes, elements: set[str], anchors: dict[str, list],
                   produced: set[str] | None = None) -> list[dict]:
    """produced: ids of the sheets that members were taken off from."""
    rows = []
    for s in sheets:
        idx = indexes[s.id.split("-")[0]]
        calls = bar_callouts(idx, s)
        if not calls:
            continue
        el, reader = READER.get(s.kind, (None, ""))
        if s.kind in PLANS:
            continue                                   # plans give counts, not bars
        used = s.id in selected_ids and el in elements
        if not used:
            why = "sheet not selected (older revision, other floor or copy)" if s.id not in selected_ids else \
                  (f"'{el}' not selected for this run" if el else "no reader for this kind of sheet")
            rows.append({"sheet": s.id, "kind": s.kind, "title": s.title, "reader": "-", "callouts": len(calls),
                         "matched": 0, "missed": [(c.text, c.title, c.x, c.y) for c in calls], "note": why})
            continue
        pts = anchors.get(s.id)
        if pts is None and produced is not None and s.id not in produced:
            rows.append({"sheet": s.id, "kind": s.kind, "title": s.title, "reader": reader, "callouts": len(calls),
                         "matched": 0, "missed": [(c.text, c.title, c.x, c.y) for c in calls],
                         "note": "the reader found nothing on this sheet"})
            continue
        if pts is None:                                # table / legend reader: whole sheet
            rows.append({"sheet": s.id, "kind": s.kind, "title": s.title, "reader": reader, "callouts": len(calls),
                         "matched": len(calls), "missed": [], "note": "read as a whole (schedule / legend)"})
            continue
        hit, miss = match(calls, pts)
        rows.append({"sheet": s.id, "kind": s.kind, "title": s.title, "reader": reader, "callouts": len(calls),
                     "matched": len(hit), "missed": [(c.text, c.title, c.x, c.y) for c in miss], "note": ""})
    return rows
