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
    kind: Literal["beam_detail", "slab_rf", "column_schedule", "framing_plan", "column_layout",
                  "raft_mesh", "raft_bottom_extra", "raft_top_extra", "raft_section", "pedestal_detail",
                  "footing_detail", "foundation_layout", "wall_detail", "slab_bottom_extra", "slab_top_extra",
                  "raft_face", "other"] = "other"
    kind_source: str = "keywords"
    superseded_by: Optional[str] = None         # id of a later revision of the same drawing
    n_entities: int = 0
    text_height: float = 0.0                    # median annotation text height
    layout: str = ""                            # paper-space layout of the viewport ("" = model-space sheet)
    scale: float = 0.0                          # viewport scale (model units per paper unit), paper-space sheets
    content_sig: str = ""                       # hash of the texts inside: equal for true copies only
    off_sheet: bool = False                     # model-space drawing on no paper-space sheet (ignored, SH8)
    view_note: str = ""                         # twisted / clipped viewport (SH2): the box is only a bounding box
    level: str = ""                             # framing level read from the title (IN5), e.g. '7th floor framing (site: 6th floor roof)'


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


# ----------------------------------------------------------------------------- foundations
class FoundationBarSet(BaseModel):
    role: Literal["bottom", "top", "extra_bottom", "extra_top", "side", "vertical", "horizontal", "dowel", "tie", "other"]
    direction: Literal["along_length", "along_width", "vertical", "horizontal", "ring", "other"] = Field(
        description="Which way the bars run: along_length = parallel to the longer side")
    dia: int
    spacing_mm: Optional[int] = Field(description="Spacing if given as dia@spacing, else null")
    count: Optional[int] = Field(description="Number of bars if given as a count (e.g. 6-16), else null")
    bar_length_mm: Optional[float] = Field(description="Straight length of one bar only if dimensioned or written, else null")
    legs: Literal["none", "one", "both"] = Field(description="Bends/legs drawn at the bar ends")
    leg_mm: Optional[float] = Field(description="Leg length if dimensioned, else null")
    faces: int = Field(description="Faces or layers this set is on (2 for 'each face' or 'T&B'), else 1")
    callout: str = Field(description="The text as written, e.g. '12#@150 B/W'")


class FootingEntryExtract(BaseModel):
    marks: list[str] = Field(description="Footing marks sharing this entry, e.g. ['F-2'] or ['F3','F4']")
    kind: Literal["isolated", "combined", "strip", "pile_cap", "other"]
    shape: Literal["flat", "sloped", "stepped"]
    length_mm: float = Field(description="Longer plan side (or running length for a strip footing)")
    width_mm: float
    depth_mm: Optional[float] = Field(description="Overall depth D (at the column for sloped footings)")
    edge_depth_mm: Optional[float] = Field(description="Depth at the edge for sloped footings, else null")
    bar_sets: list[FoundationBarSet]
    confidence: Confidence
    issues: list[str]


class FootingSheetExtract(BaseModel):
    entries: list[FootingEntryExtract]
    issues: list[str]


class WallEntryExtract(BaseModel):
    name: str = Field(description="Wall as identified on the drawing, e.g. 'Lift pit wall', 'STP wall section P-P'")
    thickness_mm: float
    length_mm: float = Field(description="Running length of one such wall (for a pit: the length of this wall)")
    count: int = Field(description="How many such walls, e.g. '(230X3160)*2' -> 2; 1 if not stated")
    height_mm: float = Field(description="Height of the wall from the raft/base top to its top")
    embed_mm: Optional[float] = Field(description="How far verticals go into the raft/base below, if shown")
    bar_sets: list[FoundationBarSet] = Field(description="Verticals (role vertical), horizontals (role horizontal), ties")
    confidence: Confidence
    issues: list[str]


class WallSheetExtract(BaseModel):
    walls: list[WallEntryExtract]
    issues: list[str]


class RaftExtraBar(BaseModel):
    position: Literal["top", "bottom"]
    direction: Literal["x", "y"] = Field(description="Direction the bars run (x = horizontal on the sheet)")
    dia: int
    spacing_mm: int
    bar_length_mm: float = Field(description="Length of one bar in mm, from the dimensions of the extra zone")
    distribution_mm: float = Field(description="Width over which the bars are spread, in mm")
    anchor_x: float = Field(description="Model x of the middle of the zone / distribution arrow")
    anchor_y: float
    label: str = Field(description="Where it is, e.g. 'PA-10 to PB-21' or 'between B-10 & B-14'")
    length_basis: str
    confidence: Confidence


class RaftExtraTileExtract(BaseModel):
    bars: list[RaftExtraBar]
    issues: list[str]


class MeshLegendRow(BaseModel):
    part: Literal["raft", "pit"]
    direction: Literal["x", "y"]
    layers: Literal["top", "bottom", "both"]
    dia: int
    spacing_mm: int


class FoundationNotesExtract(BaseModel):
    raft_depth_mm: Optional[int] = Field(description="Raft thickness from sections or notes, null if not given")
    cover_mm: Optional[int] = Field(description="Clear cover to raft / foundation bars, null if not given")
    lap_d: Optional[float] = Field(description="Lap length in bar diameters for foundation bars if stated, else null")
    mesh: list[MeshLegendRow] = Field(description="Through (basic) mesh rows of the reinforcement legend")
    pedestal_drop_mm: Optional[int] = Field(description="Depth of the pedestal / drop below or above the raft, if shown")
    pedestal_main_dia: Optional[int] = Field(description="Main (bent) bars of the typical pedestal detail, if shown")
    pedestal_main_spacing_mm: Optional[int]
    other_relevant_notes: list[str]


# ----------------------------------------------------------------------------- any member
class GenericBarSet(BaseModel):
    member_type: str = Field(description="What the member is, in plain words: 'staircase flight', 'lift pit wall', "
                                          "'water tank wall', 'pile cap', 'lintel', 'retaining wall', 'chajja', ...")
    member_mark: str = Field(description="Mark or name of the member as written (e.g. 'ST-1', 'SECTION 4-4'); '' if none")
    members_count: Optional[int] = Field(description="How many such members if the drawing says so ('TYP. FOR 12 NOS', '*2'); else null")
    detail_title: str = Field(description="Title of the detail this set is drawn in, e.g. 'SECTION Z-Z'")
    dia: int
    shape: Literal["straight", "l_bar", "u_bar", "crank", "ring", "link", "hook_180", "spiral", "other"]
    a_mm: Optional[float] = Field(description="Main length / first side / helix dia, from dimensions; null if not shown")
    b_mm: Optional[float] = Field(description="Second side / leg / crank height / pitch; null if none")
    c_mm: Optional[float] = Field(description="Third side (second leg of a U) / number of cranks / spiral height; null if none")
    bar_length_mm: Optional[float] = Field(description="Total straight length of one bar if written or dimensioned, else null")
    count: Optional[int] = Field(description="Number of bars per member if given as a count ('6-16#'), else null")
    spacing_mm: Optional[int] = Field(description="Spacing if given as dia@spacing, else null")
    distribution_mm: Optional[float] = Field(description="Length over which spaced bars are spread (wall length, flight width...), else null")
    faces: int = Field(description="Faces / layers the set is on: 2 for 'each face', 'EF', 'T&B'; else 1")
    callout: str = Field(description="The bar text as written")
    anchor_x: float = Field(description="Model x of the callout text (from the dump)")
    anchor_y: float
    confidence: Confidence


class GenericTileExtract(BaseModel):
    bar_sets: list[GenericBarSet]
    not_taken_off: list[str] = Field(description="Bar callouts you saw but could not turn into a bar set, and why "
                                                 "(e.g. 'typical detail, no quantity', 'length not dimensioned')")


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
    # Where the row's numbers come from, weakest input wins: the drawing, else an Indian Standard,
    # else an assumption. `basis` says which value and why (e.g. "IS 456 cl 26.4.2: cover 20").
    source: Literal["drawing", "IS", "assumption"] = "drawing"
    basis: str = ""

    def kg(self, conv) -> float:
        return self.nos_members * self.nos * self.nbar * self.cut_m * conv.unit_weight(self.dia)


class BBSMember(BaseModel):
    element: Literal["beam", "column", "slab", "raft", "pedestal", "chair", "footing", "wall", "other"]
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
    coverage: list[dict] = Field(default_factory=list)   # per sheet: callouts, matched, missed
