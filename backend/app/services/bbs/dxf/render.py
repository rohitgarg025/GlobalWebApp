"""Render regions of the model to PNG for Claude, drawing only entities that overlap the region
(a full render of a 150 MB file runs out of memory). A light coordinate frame with model-unit
tick labels is drawn so Claude can relate the picture to the coordinates in the text dump."""
from __future__ import annotations

import io
import logging

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from ezdxf.addons.drawing import Frontend, RenderContext  # noqa: E402
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration  # noqa: E402
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend  # noqa: E402

from .index import DxfIndex  # noqa: E402

log = logging.getLogger(__name__)
_CFG = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK, lineweight_scaling=0.35)


def _nice_step(span: float, n: int = 8) -> float:
    raw = span / n
    mag = 10 ** int(f"{raw:e}".split("e")[1])
    for m in (1, 2, 2.5, 5, 10):
        if m * mag >= raw:
            return m * mag
    return 10 * mag


def render_region(idx: DxfIndex, region: tuple[float, float, float, float], long_edge_px: int = 2400,
                  core: tuple[float, float, float, float] | None = None, grid: bool = True) -> bytes:
    """Return PNG bytes of the region. `core` (optional) is outlined with a dashed red box."""
    x0, y0, x1, y1 = region
    w, h = x1 - x0, y1 - y0
    if w >= h:
        wpx, hpx = long_edge_px, max(200, int(long_edge_px * h / w))
    else:
        hpx, wpx = long_edge_px, max(200, int(long_edge_px * w / h))
    ml, mb = (95, 30) if grid else (0, 0)   # px for tick labels (left, bottom)
    W, H = wpx + ml, hpx + mb
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
    ax = fig.add_axes([ml / W, mb / H, wpx / W, hpx / H])
    ents = idx.ents_in(x0, y0, x1, y1)
    try:
        Frontend(RenderContext(idx.doc), MatplotlibBackend(ax, adjust_figure=False), config=_CFG).draw_entities(ents)
    except Exception as exc:  # one bad entity must not lose the tile
        log.warning("render error, retrying entity by entity: %s", exc)
        fe = Frontend(RenderContext(idx.doc), MatplotlibBackend(ax, adjust_figure=False), config=_CFG)
        for e in ents:
            try:
                fe.draw_entities([e])
            except Exception:
                pass
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("auto")
    if grid:
        ax.set_axis_on()
        ax.xaxis.set_visible(True)
        ax.yaxis.set_visible(True)
        step = _nice_step(max(w, h))
        import numpy as np
        ax.set_xticks(np.arange((x0 // step + 1) * step, x1, step))
        ax.set_yticks(np.arange((y0 // step + 1) * step, y1, step))
        ax.ticklabel_format(useOffset=False, style="plain")
        ax.tick_params(labelsize=10, colors="#1f4e9a", length=4)
        ax.grid(True, color="#9ec5ff", linewidth=0.3, alpha=0.6)
        for sp in ax.spines.values():
            sp.set_color("#1f4e9a")
    else:
        ax.axis("off")
    if core:
        cx0, cy0, cx1, cy1 = core
        ax.add_patch(plt.Rectangle((cx0, cy0), cx1 - cx0, cy1 - cy0, fill=False, ls="--", lw=1.2, ec="red"))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    return buf.getvalue()
