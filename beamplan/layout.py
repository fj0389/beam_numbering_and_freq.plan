"""Page layout of the frequency-plan drawing, shared by the Visio and PNG writers.

Mirrors the reference drawing: a Downlink (FWD) chart above an Uplink (RTN) chart,
frequency ticks across the top of each, gateway rows on the outside, TWTA rows of
each polarisation either side of a polarisation divider, and a beam map on the right.
All coordinates are in inches with the origin at the bottom-left of the page.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .basemap import BORDER, LAND, SEA, countries
from .planner import DirectionPlan

C_BEAM = "#00B0F0"
C_TWTA_BG = "#BDE7F7"
C_GUARD = "#808080"
C_GW = "#002060"
C_GW_RES = "#ADB9CA"
C_TEXT = "#000000"
C_ALLOWED = "#70AD47"
POL_COLORS = ["#C00000", "#0070C0"]


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float
    fill: str | None
    line: str | None = "#000000"
    text: str = ""
    text_color: str = "#FFFFFF"
    size_pt: float = 7


@dataclass
class Text:
    x: float
    y: float
    w: float
    h: float
    text: str
    size_pt: float = 8
    align: str = "center"      # left | center | right
    bold: bool = False
    color: str = C_TEXT


@dataclass
class Line:
    pts: list[tuple[float, float]]
    color: str = "#000000"
    weight_pt: float = 0.75
    closed: bool = False
    fill: str | None = None        # fill colour for a closed outline (e.g. land on a map)


@dataclass
class Picture:
    x: float
    y: float
    w: float
    h: float
    path: str                  # PNG or JPEG file embedded as-is


@dataclass
class Page:
    width: float
    height: float
    items: list = field(default_factory=list)


ROW_H = 0.24
ROW_GAP = 0.04


def _chart(page: Page, plan: DirectionPlan, title: str, top: float, x0: float, x1: float,
           tick_ghz: float, gateways: list[dict], label_bw: bool) -> float:
    cfg = plan.cfg
    gws = [g for g in gateways]
    f_lo = min([cfg.band_start_ghz] + [g["start_ghz"] for g in gws])
    f_hi = max([cfg.band_stop_ghz] + [g["stop_ghz"] for g in gws])
    def fx(f):
        return x0 + (f - f_lo) / (f_hi - f_lo) * (x1 - x0)

    pa, pb = cfg.polarizations
    tw_a = [t for t in plan.twtas if t.pol == pa]
    tw_b = [t for t in plan.twtas if t.pol == pb]
    # Dedicated TWTAs on the outside, shared ones next to the polarisation divider.
    tw_a.sort(key=lambda t: (-1 if len(t.beams) == 1 else 0))
    tw_b.sort(key=lambda t: (0 if len(t.beams) > 1 else 1))
    gw_a = [g for g in gws if g.get("pol") == pa]
    gw_b = [g for g in gws if g.get("pol") != pa]
    rows = [("gw", g) for g in gw_a] + [("tw", t) for t in tw_a] + [("div", None)] + \
           [("tw", t) for t in tw_b] + [("gw", g) for g in gw_b]

    y_ticks = top - 0.15
    y = y_ticks - 0.30
    row_y = []
    for kind, obj in rows:
        if kind == "div":
            y -= 2 * ROW_GAP
            row_y.append(y + ROW_GAP)
            continue
        y -= ROW_H + ROW_GAP
        row_y.append(y)
    bottom = y - 0.05

    # frequency ticks and grid lines
    f = np.ceil(f_lo / tick_ghz - 1e-9) * tick_ghz
    ticks = []
    while f <= f_hi + 1e-9:
        ticks.append(round(f, 4))
        f += tick_ghz
    for t in sorted(set(ticks + [round(f_lo, 4), round(f_hi, 4)])):
        page.items.append(Line([(fx(t), y_ticks - 0.12), (fx(t), bottom)], "#000000", 0.5))
        page.items.append(Text(fx(t) - 0.3, y_ticks - 0.05, 0.6, 0.15, f"{t:g}", 7))
    page.items.append(Text(x0 - 1.45, (y_ticks + bottom) / 2 + 0.15, 1.3, 0.3, title, 12, "right"))
    # allowed user-beam frequency ranges
    for a, b in cfg.allowed_segments():
        page.items.append(Rect(fx(a), y_ticks - 0.24, fx(b) - fx(a), 0.07, C_ALLOWED, None))
    page.items.append(Text(x1 + 0.05, y_ticks - 0.28, 1.2, 0.14, "allowed range", 6, "left",
                           color="#548235"))

    bw_txt = (lambda b, a: f"B{b}: {a.bw_mhz:g} MHz") if label_bw else (lambda b, a: f"B{b}")
    by_beam = {a.beam: a for a in plan.assignments}
    for (kind, obj), ry in zip(rows, row_y):
        if kind == "div":
            page.items.append(Line([(x0 - 0.5, ry), (x1 + 0.3, ry)], "#000000", 0.75))
            page.items.append(Text(x0 - 0.55, ry + 0.02, 0.5, 0.15, pa, 6.5, "right"))
            page.items.append(Text(x0 - 0.55, ry - 0.17, 0.5, 0.15, pb, 6.5, "right"))
            continue
        if kind == "gw":
            page.items.append(Rect(fx(obj["start_ghz"]), ry, fx(obj["stop_ghz"]) - fx(obj["start_ghz"]),
                                   ROW_H, C_GW, "#000000", obj.get("name", "GW"), "#FFFFFF", 8))
            continue
        t = obj
        page.items.append(Rect(fx(t.f_start_ghz), ry, fx(t.f_stop_ghz) - fx(t.f_start_ghz), ROW_H,
                               C_TWTA_BG, None))
        prev_hi = None
        for b in t.beams:
            a = by_beam[b]
            w = fx(a.f_stop_ghz) - fx(a.f_start_ghz)
            if prev_hi is not None and a.f_start_ghz > prev_hi + 1e-9:
                page.items.append(Rect(fx(prev_hi), ry, fx(a.f_start_ghz) - fx(prev_hi), ROW_H, C_GUARD, None))
            label = bw_txt(b, a) if w > 0.95 else f"B{b}"
            page.items.append(Rect(fx(a.f_start_ghz), ry, w, ROW_H, C_BEAM, "#000000", label, "#FFFFFF", 7))
            prev_hi = a.f_stop_ghz
        page.items.append(Text(x1 + 0.05, ry + 0.04, 0.7, 0.16, t.name, 6, "left", color="#595959"))
    return bottom


def _beam_map(page: Page, beams, plan_fwd: DirectionPlan, coverage_level_db: float,
              x0: float, y0: float, w: float, h: float):
    pol_of = {a.beam: a.pol for a in plan_fwd.assignments}
    pols = list(plan_fwd.cfg.polarizations)
    polys = []
    for b in beams:
        c = min(b.contours, key=lambda c: abs(c.level_db - coverage_level_db))
        polys.append((b, c))
    lons = np.concatenate([c.lon for _, c in polys])
    lats = np.concatenate([c.lat for _, c in polys])
    lo0, lo1, la0, la1 = lons.min() - 0.8, lons.max() + 0.8, lats.min() - 0.8, lats.max() + 0.8
    kx = np.cos(np.radians((la0 + la1) / 2))
    s = min(w / ((lo1 - lo0) * kx), (h - 0.5) / (la1 - la0))
    mw, mh = (lo1 - lo0) * kx * s, (la1 - la0) * s
    ox, oy = x0 + (w - mw) / 2, y0 + 0.4 + (h - 0.5 - mh) / 2

    def xy(lon, lat):
        return ox + (lon - lo0) * kx * s, oy + (lat - la0) * s

    page.items.append(Rect(ox, oy, mw, mh, SEA, "#7F7F7F"))
    _land(page, xy, lo0, lo1, la0, la1)
    for b, c in polys:
        col = POL_COLORS[pols.index(pol_of[b.number]) % 2] if b.number in pol_of else "#000000"
        page.items.append(Line([xy(a, o) for a, o in zip(c.lon, c.lat)], col, 1.0, closed=True))
        bx, by = xy(b.lon0, b.lat0)
        page.items.append(Text(bx - 0.2, by - 0.1, 0.4, 0.2, str(b.number), 10, bold=True))
    # lon/lat ticks
    for lon in range(int(np.ceil(lo0)), int(lo1) + 1, 5 if lo1 - lo0 > 12 else 2):
        x, _ = xy(lon, la0)
        page.items.append(Text(x - 0.2, oy - 0.18, 0.4, 0.15, f"{lon}°E", 6))
    for lat in range(int(np.ceil(la0)), int(la1) + 1, 5 if la1 - la0 > 12 else 2):
        _, yy = xy(lo0, lat)
        page.items.append(Text(ox - 0.45, yy - 0.07, 0.42, 0.15, f"{lat}°N", 6, "right"))
    # legend
    lx, ly = ox, oy - 0.42
    for k, p in enumerate(pols):
        page.items.append(Line([(lx, ly + 0.08), (lx + 0.3, ly + 0.08)], POL_COLORS[k], 1.5))
        page.items.append(Text(lx + 0.35, ly, 1.0, 0.16, f"FWD {p}", 7, "left"))
        lx += 1.2
    page.items.append(Text(lx, ly, 2.0, 0.16, f"Beam contour: {coverage_level_db:g} dB", 7, "left"))
    page.items.append(Text(ox, oy + mh + 0.05, mw, 0.2, "Beam map (FWD polarisation)", 9, "left", bold=True))


def _land(page: Page, xy, lo0, lo1, la0, la1):
    """Country outlines (land filled) as the map background."""
    for poly in countries(lo0, lo1, la0, la1):
        pts = [xy(a, o) for a, o in poly]
        page.items.append(Line(pts, BORDER, 0.4, closed=True, fill=LAND))


def build_page(plans: dict[str, DirectionPlan], beams, gateways: dict, coverage_level_db: float,
               tick_ghz: float, title: str) -> Page:
    x0, x1 = 2.0, 10.6
    # compute height from content
    def n_rows(d):
        p = plans[d]
        return len(p.twtas) + len(gateways.get(d, [])) + 1
    height = 1.0 + sum(0.6 + n_rows(d) * (ROW_H + ROW_GAP) for d in plans) + 0.4
    height = max(height, 8.5)
    page = Page(17.0, round(height, 2))
    page.items.append(Text(0.3, height - 0.55, 10, 0.35, title, 14, "left", bold=True))
    top = height - 0.8
    names = {"FWD": "Downlink", "RTN": "Uplink"}
    for d, plan in plans.items():
        bottom = _chart(page, plan, f"{names.get(d, d)}\n({d})", top, x0, x1, tick_ghz,
                        gateways.get(d, []), label_bw=True)
        top = bottom - 0.35
    if "FWD" in plans:
        _beam_map(page, beams, plans["FWD"], coverage_level_db, 11.4, 0.8, 5.3, height - 2.0)
    return page


# ---------------------------------------------------------------- gateway page

C_GW_BLOCK = "#8EA9DB"


def _gw_chart(page: Page, fp, gp, title: str, top: float, x0: float, x1: float, tick_ghz: float) -> float:
    f_lo, f_hi = fp.ranges[0][0], fp.ranges[-1][1]

    def fx(f):
        return x0 + (f - f_lo) / (f_hi - f_lo) * (x1 - x0)

    rows = [(g, p) for g in range(1, gp.n_active + 1) for p in gp.pols_used]
    y_ticks = top - 0.15
    y = y_ticks - 0.30
    row_y = []
    for k, (g, p) in enumerate(rows):
        if k and rows[k - 1][0] != g:
            y -= 0.10
            page.items.append(Line([(x0 - 1.15, y + ROW_GAP / 2), (x1 + 0.3, y + ROW_GAP / 2)], "#7F7F7F", 0.5))
        y -= ROW_H + ROW_GAP
        row_y.append(y)
    bottom = y - 0.05
    f = np.ceil(f_lo / tick_ghz - 1e-9) * tick_ghz
    ticks = []
    while f <= f_hi + 1e-9:
        ticks.append(round(f, 4))
        f += tick_ghz
    for t in sorted(set(ticks + [round(f_lo, 4), round(f_hi, 4)])):
        page.items.append(Line([(fx(t), y_ticks - 0.12), (fx(t), bottom)], "#000000", 0.5))
        page.items.append(Text(fx(t) - 0.3, y_ticks - 0.05, 0.6, 0.15, f"{t:g}", 7))
    for a, b in fp.ranges:
        page.items.append(Rect(fx(a), y_ticks - 0.24, fx(b) - fx(a), 0.07, C_ALLOWED, None))
    page.items.append(Text(x0 - 3.0, (y_ticks + bottom) / 2 + 0.15, 1.75, 0.3, title, 11, "right"))
    for (g, p), ry in zip(rows, row_y):
        page.items.append(Text(x0 - 1.15, ry + 0.04, 1.1, 0.16, f"GW{g} {p}", 7, "right", bold=True))
        for x in [q for q in fp.placed if q.gw == g and q.pol == p]:
            bx = fx(x.f_start_ghz)
            bw = fx(x.f_stop_ghz) - bx
            page.items.append(Rect(bx, ry, bw, ROW_H, C_TWTA_BG, "#7F7F7F"))
            prev = None
            for beam, s0, s1 in x.block.beam_offsets:
                a0 = fx(x.f_start_ghz + s0 / 1000)
                a1 = fx(x.f_start_ghz + s1 / 1000)
                if prev is not None and a0 > prev + 1e-6:
                    page.items.append(Rect(prev, ry, a0 - prev, ROW_H, C_GUARD, None))
                lbl = f"B{beam}: {s1 - s0:g} MHz" if a1 - a0 > 0.95 else f"B{beam}"
                page.items.append(Rect(a0, ry, a1 - a0, ROW_H, C_BEAM, "#000000", lbl, "#FFFFFF", 7))
                prev = a1
        page.items.append(Line([(x1 + 0.02, ry), (x1 + 0.02, ry + ROW_H)], "#FFFFFF", 0.1))
    return bottom


def build_gw_page(gp, user_beams, tick_ghz: float, title: str) -> Page:
    x0, x1 = 3.3, 10.8
    n_rows = gp.n_active * len(gp.pols_used)
    height = max(8.5, 2.2 + len(gp.feeders) * (0.8 + n_rows * (ROW_H + ROW_GAP) + gp.n_active * 0.1))
    page = Page(17.0, round(height, 2))
    page.items.append(Text(0.3, height - 0.55, 12, 0.35, title + " — gateway frequency plan", 14, "left", bold=True))
    band = {"Ka": "Ka FSS", "QV": "Q/V"}.get(gp.cfg.band, gp.cfg.band)
    tot = {d: sum(x.block.width_mhz for x in fp.placed) for d, fp in gp.feeders.items()}
    summ = (f"{band} gateways: {gp.n_active} active, "
            f"{'dual' if gp.pol_mode_used == 'dual' else 'single'} polarisation"
            f" ({' / '.join(gp.pols_used)}), guard {gp.cfg.guard_mhz:g} MHz.   "
            + "   ".join(f"{fp.link} ({d}): {tot[d]:g} MHz" for d, fp in gp.feeders.items()))
    page.items.append(Text(0.3, height - 0.85, 14, 0.22, summ, 9, "left"))
    top = height - 1.1
    for d, fp in gp.feeders.items():
        bottom = _gw_chart(page, fp, gp, f"{fp.link}\n({d} feeder)", top, x0, x1, tick_ghz)
        top = bottom - 0.35
    if gp.sites and user_beams:
        _site_map(page, gp, user_beams, 11.4, 0.8, 5.3, height - 2.2)
    return page


def _site_map(page: Page, gp, beams, x0, y0, w, h):
    edges = [min(b.contours, key=lambda c: c.level_db) for b in beams]
    lons = np.concatenate([c.lon for c in edges] + [np.array([s.lon for s in gp.sites])])
    lats = np.concatenate([c.lat for c in edges] + [np.array([s.lat for s in gp.sites])])
    lo0, lo1, la0, la1 = lons.min() - 1, lons.max() + 1, lats.min() - 1, lats.max() + 1
    kx = np.cos(np.radians((la0 + la1) / 2))
    s = min(w / ((lo1 - lo0) * kx), (h - 0.5) / (la1 - la0))
    mw, mh = (lo1 - lo0) * kx * s, (la1 - la0) * s
    ox, oy = x0 + (w - mw) / 2, y0 + 0.4 + (h - 0.5 - mh) / 2

    def xy(lon, lat):
        return ox + (lon - lo0) * kx * s, oy + (lat - la0) * s

    page.items.append(Rect(ox, oy, mw, mh, SEA, "#7F7F7F"))
    _land(page, xy, lo0, lo1, la0, la1)
    page.items.append(Text(ox, oy + mh + 0.05, mw, 0.2, "Proposed gateway sites (outside user-beam contours)",
                           9, "left", bold=True))
    for b, c in zip(beams, edges):
        page.items.append(Line([xy(a, o) for a, o in zip(c.lon, c.lat)], "#4472C4", 0.75, closed=True))
        bx, by = xy(b.lon0, b.lat0)
        page.items.append(Text(bx - 0.2, by - 0.1, 0.4, 0.2, str(b.number), 8, color="#2F5597"))
    for st in gp.sites:
        px, py = xy(st.lon, st.lat)
        col = "#C00000" if st.role == "active" else "#ED7D31"
        page.items.append(Rect(px - 0.06, py - 0.06, 0.12, 0.12, col, "#000000"))
        page.items.append(Text(px + 0.08, py - 0.02, 1.4, 0.16, st.name, 8, "left", bold=True, color=col))
    page.items.append(Rect(ox, oy - 0.36, 0.12, 0.12, "#C00000", "#000000"))
    page.items.append(Text(ox + 0.17, oy - 0.38, 1.0, 0.16, "active gateway", 7, "left"))
    page.items.append(Rect(ox + 1.3, oy - 0.36, 0.12, 0.12, "#ED7D31", "#000000"))
    page.items.append(Text(ox + 1.47, oy - 0.38, 1.0, 0.16, "spare gateway", 7, "left"))
    page.items.append(Text(ox + 2.6, oy - 0.38, 2.6, 0.16, "blue: outermost user-beam contours", 7, "left"))


def build_image_page(image_path: str, title: str, note: str = "") -> Page:
    """A page holding one picture (e.g. the numbered contour plot), scaled to fit."""
    from PIL import Image as _Im
    with _Im.open(image_path) as im:
        iw, ih = im.size
    page = Page(17.0, 11.0)
    page.items.append(Text(0.3, 10.45, 16.4, 0.35, title, 14, "left", bold=True))
    if note:
        page.items.append(Text(0.3, 10.15, 16.4, 0.22, note, 9, "left"))
    box_w, box_h = 16.4, 9.6
    k = min(box_w / iw, box_h / ih)
    w, h = iw * k, ih * k
    page.items.append(Picture(0.3 + (box_w - w) / 2, 0.3 + (box_h - h) / 2, w, h, image_path))
    return page
