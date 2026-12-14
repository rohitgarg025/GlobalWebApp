import math
import unittest

from app.services.bbs.compute.beams import beam_members
from app.services.bbs.compute.columns import column_members, faces, tie_zones
from app.services.bbs.compute.common import ring, straight_rows
from app.services.bbs.compute.slabs import slab_members
from app.services.bbs.conventions import get_conventions
from app.services.bbs.models import (BarGroup, BeamBar, BeamLineExtract, BeamSpan, ColumnEntryExtract, SlabBarExtract,
                        SlabLegendEntry, StirrupLegendEntry, StirrupZone, TieLegendEntry)

CONV = get_conventions()


def test_ring_matches_site_formula():
    # site BBS: =2*(0.24+0.64+0.12)-(2*5*0.012) -> 1.88 for a 12 mm ring 240x640
    cut, f = ring(240, 640, 12, 10, 5, 2)
    assert math.isclose(cut, 1880)
    assert math.isclose(eval(f.replace("*", "*")), 1.88)
    # column outer ring 8 mm 520x520 -> 2.16
    assert math.isclose(ring(520, 520, 8, 10, 5, 2)[0], 2160)


def test_long_bar_is_cut_with_laps():
    rows = straight_rows("Top Main Bar 2-20#", 2, 20, 18750, CONV, 50)
    assert rows[0].nbar == 4 and math.isclose(rows[0].cut_m, 9.375)
    assert rows[1].desc == "Lap" and rows[1].nbar == 2 and math.isclose(rows[1].cut_m, 1.0)


def _line():
    return BeamLineExtract(
        marks=["B1"], label_x=0, label_y=0, deleted=False, confidence="high", issues=[],
        spans=[BeamSpan(mark="B1", width_mm=300, depth_mm=700, x_start=0, x_end=6000,
                        stirrup_zones=[StirrupZone(code="C1", dia=None, legs=None, spacing_mm=None, length_mm=1500),
                                       StirrupZone(code="C4", dia=None, legs=None, spacing_mm=None, length_mm=None),
                                       StirrupZone(code="C1", dia=None, legs=None, spacing_mm=None, length_mm=1500)])],
        bars=[BeamBar(position="top", count=2, dia=20, x_start=-300, x_end=6300, left_end="bent", right_end="bent",
                      left_leg_mm=None, right_leg_mm=None, callout="2-20"),
              BeamBar(position="bottom", count=3, dia=25, x_start=-300, x_end=6300, left_end="straight", right_end="straight",
                      left_leg_mm=None, right_leg_mm=None, callout="3-25")])


def test_beam_rows():
    legend = [StirrupLegendEntry(code="C1", dia=10, legs=2, spacing_mm=100), StirrupLegendEntry(code="C4", dia=10, legs=2, spacing_mm=175)]
    mems, review = beam_members([_line()], legend, {"B1": 2}, CONV)
    rows = mems[0].rows
    top = rows[0]
    # 6600 + 2 legs of D/2 (350) - 2 bends x 2d
    assert math.isclose(top.cut_m, (6600 + 700 - 80) / 1000)
    assert top.nos_members == 2
    rings = [r for r in rows if r.desc.startswith("Ring")]
    assert [r.nbar for r in rings] == [16, 18, 15]       # 1500/100 +1, 3000/175, 1500/100
    assert rings[0].dim == "250x650"


def test_columns_zones_and_links():
    z = tie_zones(CONV, 1100)
    assert z["l0"] == 1100 and math.isclose(z["mid"], 2600 - 2200)
    assert faces(22, 600, 1100) == (5, 8)
    e = ColumnEntryExtract(marks=["C12", "C20"], shape="rectangular", b_mm=600, d_mm=1100,
                           bars=[BarGroup(count=4, dia=25), BarGroup(count=8, dia=20), BarGroup(count=10, dia=16)],
                           bars_along_b=None, bars_along_d=None, tie_legend_id="20", tie_text="", band_label="5TH TO 7TH",
                           confidence="high", issues=[])
    lg = {"20": TieLegendEntry(legend_id="20", end_zone_dia=10, end_zone_spacing_mm=100, mid_zone_dia=8,
                               mid_zone_spacing_mm=250, inner_dia=None, inner_spacing_mm=None, description="")}
    mems, review = column_members([(e, "S1")], lg, {"C12": 1, "C20": 1}, CONV)
    rows = mems[0].rows
    assert rows[0].nos_members == 2 and math.isclose(rows[0].cut_m, 3.2)
    assert math.isclose(rows[1].cut_m, 1.25)            # 50d lap of 25
    ringA = next(r for r in rows if r.desc.startswith("Ring zone A"))
    assert ringA.nbar == 2 * 11 + 6                      # two 1100 zones @100 + 600 joint @100
    assert any("assumed" in r.text for r in review)


def test_slab_copies_identical_panels():
    bars = [SlabBarExtract(panel_mark="S3", letter="L", dia=None, spacing_mm=None, position="bottom", direction="y",
                           bar_length_mm=3825, distribution_mm=6825, anchor_x=0, anchor_y=0, length_basis="span", confidence="high")]
    labels = {"S3": [(0, 0), (10000, 0), (20000, 0), (30000, 0)]}
    mems, review = slab_members(bars, [SlabLegendEntry(letter="L", dia=10, spacing_mm=150)], labels, CONV)
    r = mems[0].rows[0]
    assert r.nbar == 46 and r.nos_members == 4.0 and math.isclose(r.cut_m, 4.125)


class ComputeTests(unittest.TestCase):
    """The checks above, for `python -m unittest discover -s tests`."""


for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and callable(_fn):
        setattr(ComputeTests, _name, lambda self, _fn=_fn: _fn())
del _name, _fn
