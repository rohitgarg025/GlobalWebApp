"""Data models.

`*Extract` models are the structured outputs Claude must return (sent as JSON schema via
structured outputs, so every field is required; use null where the drawing does not say).
Coordinates are model-space units of the DXF (normally mm), exactly as given in the text dump.
`BBSRow`/`BBSMember` are the computed schedule."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Confidence = Literal["high", "medium", "low"]


# ----------------------------------------------------------------------------- sheets
class SheetInfo(BaseModel):
    id: str
    bbox: tuple[float, float, float, float]     # x0, y0, x1, y1 (model units)
    title: str = ""
    drawing_no: str = ""
    revision: str = ""
    date: str = ""
    kind: Literal["beam_detail", "slab_rf", "column_schedule", "framing_plan", "column_layout", "other"] = "other"
    kind_source: str = "keywords"
    superseded_by: Optional[str] = None         # id of a later revision of the same drawing
    n_entities: int = 0
    text_height: float = 0.0                    # median annotation text height


# ----------------------------------------------------------------------------- beams
class StirrupLegendEntry(BaseModel):
    code: str = Field(description="Legend code as written, e.g. 'C4' or 'B11'")
    dia: int
    legs: int
    spacing_mm: int


class StirrupZone(BaseModel):
    code: Optional[str] = Field(description="Legend code if the zone is labelled with one, else null")
    dia: Optional[int] = Field(description="Stirrup bar dia if written directly, else null (taken from legend)")
    legs: Optional[int]
    spacing_mm: Optional[int]
    length_mm: Optional[float] = Field(description="Zone length from its dimension text in mm; null if not dimensioned (remainder of span)")


class BeamSpan(BaseModel):
    mark: str = Field(description="Beam mark of this span, e.g. 'B12A'")
    width_mm: int
    depth_mm: int
    x_start: float = Field(description="Model x of the left support face (start of clear span)")
    x_end: float = Field(description="Model x of the right support face (end of clear span)")
    stirrup_zones: list[StirrupZone] = Field(description="Left to right")


class BeamBar(BaseModel):
    position: Literal["top", "bottom", "side"]
    count: int
    dia: int
    x_start: float = Field(description="Model x where the bar starts (left end of its horizontal part)")
    x_end: float = Field(description="Model x where the bar ends")
    left_end: Literal["straight", "bent", "lapped"] = Field(description="'bent' if the drawing shows a bend/leg at the left end")
    right_end: Literal["straight", "bent", "lapped"]
    left_leg_mm: Optional[float] = Field(description="Leg length in mm only if dimensioned or written, else null")
    right_leg_mm: Optional[float]
    callout: str = Field(description="The callout text exactly as written, e.g. '2-25 +1-20'")


class BeamLineExtract(BaseModel):
    marks: list[str] = Field(description="All beam marks of this continuous elevation, left to right")
    label_x: float = Field(description="Model x of the first mark label of this line")
    label_y: float
    spans: list[BeamSpan]
    bars: list[BeamBar] = Field(description="One entry per distinct bar run; a callout with '+' is a separate entry")
    deleted: bool = Field(description="True if the elevation is marked deleted/cancelled")
    confidence: Confidence
    issues: list[str] = Field(description="Anything ambiguous or unreadable, in plain words")


class BeamRowExtract(BaseModel):
    lines: list[BeamLineExtract]
    row_issues: list[str]


# ----------------------------------------------------------------------------- columns
class BarGroup(BaseModel):
    count: int
    dia: int


class TieLegendEntry(BaseModel):
    legend_id: str = Field(description="Tie type / legend number as written, e.g. '20'")
    end_zone_dia: int
    end_zone_spacing_mm: int
    mid_zone_dia: int
    mid_zone_spacing_mm: int
    inner_dia: Optional[int] = Field(description="Inner ties/links dia if different from outer, else null")
    inner_spacing_mm: Optional[int]
    description: str


class ColumnEntryExtract(BaseModel):
    marks: list[str] = Field(description="All marks sharing this entry, e.g. ['C12','C20']")
    shape: Literal["rectangular", "circular", "wall"]
    b_mm: int = Field(description="Smaller side (or wall thickness, or circle dia)")
    d_mm: int = Field(description="Larger side (or wall length)")
    bars: list[BarGroup]
    bars_along_b: Optional[int] = Field(description="Bars on one b face incl. corners, if the section shows it")
    bars_along_d: Optional[int] = Field(description="Bars on one d face incl. corners")
    tie_legend_id: Optional[str]
    tie_text: str = Field(description="Tie text exactly as written in the cell if no legend id")
    band_label: str = Field(description="Floor band of this entry as written, e.g. '5TH TO 7TH FLOOR'")
    confidence: Confidence
    issues: list[str]


class ColumnSheetExtract(BaseModel):
    band_labels_seen: list[str]
    entries: list[ColumnEntryExtract]
    tie_legend: list[TieLegendEntry]
    issues: list[str]


# ----------------------------------------------------------------------------- slabs
class SlabLegendEntry(BaseModel):
    letter: str
    dia: int
    spacing_mm: int


class SlabBarExtract(BaseModel):
    panel_mark: Optional[str] = Field(description="Slab mark of the panel, e.g. 'S11', null if not marked")
    letter: Optional[str] = Field(description="Bar letter from the legend, null if bar written directly")
    dia: Optional[int]
    spacing_mm: Optional[int]
    position: Literal["top", "bottom"]
    direction: Literal["x", "y"] = Field(description="Direction the bars run (x = horizontal on the sheet)")
    bar_length_mm: float = Field(description="Straight length of one bar in mm, from dimensions or support-to-support span")
    distribution_mm: float = Field(description="Width over which the bars are spread, in mm")
    anchor_x: float = Field(description="Model x of the middle of the distribution arrow")
    anchor_y: float
    length_basis: str = Field(description="How bar_length_mm was found, e.g. 'dim 1200+600+beam 300'")
    confidence: Confidence


class SlabTileExtract(BaseModel):
    bars: list[SlabBarExtract]
    panels_seen: list[str]
    issues: list[str]


class SheetNotesExtract(BaseModel):
    stirrup_legend: list[StirrupLegendEntry]
    slab_legend: list[SlabLegendEntry]
    default_slab_thickness_mm: Optional[int]
    lap_length_note: str
    cover_note: str
    other_relevant_notes: list[str]


# ----------------------------------------------------------------------------- output
class BBSRow(BaseModel):
    desc: str
    dim: str = ""
    nos_members: float = 1
    nos: float = 1
    nbar: float
    dia: int
    cut_m: float
    cut_formula: Optional[str] = None     # Excel formula text (without '=') if it helps the reader
    remark: str = ""

    def kg(self, conv) -> float:
        return self.nos_members * self.nos * self.nbar * self.cut_m * conv.unit_weight(self.dia)


class BBSMember(BaseModel):
    element: Literal["beam", "column", "slab", "other"]
    item: str
    description: str = ""
    dims: str = ""
    remark: str = ""
    sheet_id: str = ""
    rows: list[BBSRow] = Field(default_factory=list)


class ReviewItem(BaseModel):
    element: str
    severity: Literal["check", "assumption", "info"] = "check"
    text: str
    ref: str = ""


class BBSResult(BaseModel):
    project: str = ""
    company: str = "GLOBAL BUILDESTATE PROJECTS PVT. LTD."
    conventions: str = ""
    sheets: list[SheetInfo] = Field(default_factory=list)
    members: list[BBSMember] = Field(default_factory=list)
    review: list[ReviewItem] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
