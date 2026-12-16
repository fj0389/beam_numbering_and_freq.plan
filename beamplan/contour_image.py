"""Number the beams on a contour plot image (PNG / JPEG), e.g. exported from SatSoft.

The image keeps its own colours, map and contours. The tool only works out where the image
sits on the Earth (or in the satellite's view) by fitting the GXT contours to the contour
lines it finds in the picture, then writes a beam number at each beam centre.

Alignment:
* automatic: coloured (or dark) thin lines are taken as contour pixels and the GXT contours
  are fitted to them (scale and offset in x and y). Map projections tried: plain lon/lat,
  Mercator and the satellite view (azimuth / elevation from the GEO satellite).
* manual: two or more reference points "pixel x, pixel y, lon, lat" with a chosen projection.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .pattern import to_sat_angles

PROJECTIONS = {
    "lonlat": "longitude / latitude (plate carree)",
    "mercator": "Mercator",
    "satview": "satellite view (azimuth / elevation from the satellite)",
}


@dataclass
class ImageFit:
    projection: str
    params: tuple[float, float, float, float]      # x = ax*u + bx ; y = ay*v + by (pixels)
    method: str                                      # auto | manual
    match_fraction: float = float("nan")             # share of GXT contour points on an image line
    median_px: float = float("nan")                  # median distance GXT point -> image line
    coverage: float = float("nan")                   # share of image line pixels explained by GXT
    levels_found: list[float] = field(default_factory=list)
    plot_box: tuple[float, float, float, float] | None = None   # x0, y0, x1, y1 of the contour area
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.method == "manual" or (self.match_fraction >= 0.6 and self.coverage >= 0.35)


# ---------------------------------------------------------------- projections

def project(lon, lat, projection: str, sat_lon: float) -> tuple[np.ndarray, np.ndarray]:
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    if projection == "lonlat":
        return lon, lat
    if projection == "mercator":
        return lon, np.degrees(np.log(np.tan(np.radians(45 + np.clip(lat, -85, 85) / 2))))
    if projection == "satview":
        return to_sat_angles(lon, lat, sat_lon)
    raise ValueError(f"unknown projection '{projection}'; use one of {', '.join(PROJECTIONS)}")


def _to_px(u, v, p):
    ax, bx, ay, by = p
    return ax * np.asarray(u) + bx, ay * np.asarray(v) + by


# ---------------------------------------------------------------- contour pixels

def line_mask(rgb: np.ndarray, lines: str = "coloured") -> np.ndarray:
    """Thin-line pixels: 'coloured' (saturated colours), 'dark' (black / dark grey) or 'any'."""
    from matplotlib.colors import rgb_to_hsv
    from scipy import ndimage

    hsv = rgb_to_hsv(rgb[..., :3].astype(float) / 255.0)
    s, v = hsv[..., 1], hsv[..., 2]
    coloured = (s > 0.35) & (v > 0.30)
    dark = v < 0.35
    mask = {"coloured": coloured, "dark": dark, "any": coloured | dark}.get(lines)
    if mask is None:
        raise ValueError("contour line colour must be 'coloured', 'dark' or 'any'")
    # Remove filled areas (sea, land fills, colour bars): keep only thin strokes.
    k = max(5, int(round(min(rgb.shape[:2]) / 150)) | 1)
    filled = ndimage.binary_opening(mask, structure=np.ones((k, k)))
    filled = ndimage.binary_dilation(filled, iterations=2)
    return mask & ~filled


def _main_cluster(mask: np.ndarray) -> np.ndarray:
    """Keep the largest group of line pixels (drops legends and title text)."""
    from scipy import ndimage
    if not mask.any():
        return mask
    grow = max(3, int(min(mask.shape) / 40))
    lab, n = ndimage.label(ndimage.binary_dilation(mask, iterations=grow))
    if n <= 1:
        return mask
    sizes = ndimage.sum(mask, lab, index=np.arange(1, n + 1))
    return mask & (lab == 1 + int(np.argmax(sizes)))


# ---------------------------------------------------------------- fitting

def _contour_points(beams, projection, sat_lon, step_px_hint=None):
    """All GXT contour points per level in projection units, densified along each contour."""
    per_level: dict[float, list[np.ndarray]] = {}
    for b in beams:
        for c in b.contours:
            u, v = project(c.lon, c.lat, projection, sat_lon)
            uu = np.r_[u, u[:1]]
            vv = np.r_[v, v[:1]]
            # densify: ~4 points per original segment
            t = np.linspace(0, 1, 4, endpoint=False)
            du, dv = np.diff(uu), np.diff(vv)
            pu = (uu[:-1, None] + du[:, None] * t).ravel()
            pv = (vv[:-1, None] + dv[:, None] * t).ravel()
            per_level.setdefault(round(c.level_db, 3), []).append(np.c_[pu, pv])
    return {lv: np.vstack(a) for lv, a in per_level.items()}


def _cost_fn(dt, pts, cap):
    from scipy.ndimage import map_coordinates
    h, w = dt.shape

    def cost(p):
        x, y = _to_px(pts[:, 0], pts[:, 1], p)
        d = map_coordinates(dt, [y, x], order=1, mode="constant", cval=cap)
        return float(np.mean(np.minimum(d, cap)))
    return cost


class _Correlator:
    """Normalised cross-correlation of rasterised GXT contours with a line mask (FFT, with the
    mask spectrum computed once)."""

    def __init__(self, cmask: np.ndarray, max_ratio: float = 2.0):
        from scipy import fft
        self.fft = fft
        self.H, self.W = cmask.shape
        self.max_ratio = max_ratio
        self.P = fft.next_fast_len(int(self.H * (1 + max_ratio)) + 2)
        self.Q = fft.next_fast_len(int(self.W * (1 + max_ratio)) + 2, real=True)
        t = cmask.astype(np.float32)
        self.tsum = float(t.sum())
        self.T = fft.rfft2(t, s=(self.P, self.Q), workers=-1)

    def best(self, pts: np.ndarray, ax: float, ay: float):
        from scipy import ndimage
        x = ax * pts[:, 0]
        y = ay * pts[:, 1]
        x0, y0 = x.min(), y.min()
        xi = np.round(x - x0).astype(int)
        yi = np.round(y - y0).astype(int)
        if xi.max() > self.max_ratio * self.W or yi.max() > self.max_ratio * self.H or xi.max() < 8:
            return None
        ras = np.zeros((yi.max() + 1, xi.max() + 1), bool)
        ras[yi, xi] = True
        ras = ndimage.binary_dilation(ras).astype(np.float32)
        n = float(ras.sum())
        c = self.fft.irfft2(self.T * np.conj(self.fft.rfft2(ras, s=(self.P, self.Q), workers=-1)),
                            s=(self.P, self.Q), workers=-1)
        k = int(np.argmax(c))
        dy, dx = np.unravel_index(k, c.shape)
        if dy >= self.H:
            dy -= self.P
        if dx >= self.W:
            dx -= self.Q
        # normalised: a shrunken GXT that sits on a few lines scores low
        return float(c.flat[k] / np.sqrt(n * self.tsum)), (ax, dx - x0, ay, dy - y0)


def _search(corr: _Correlator, levels: dict, s_list, r_list):
    """Best (score, params, level) per (scale, aspect), best first."""
    cands = []
    for sc in s_list:
        for r in r_list:
            best = None
            for lv, pts in levels.items():
                b = corr.best(pts, sc, -r * sc)
                if b and (best is None or b[0] > best[0]):
                    best = (b[0], b[1], lv)
            if best:
                cands.append(best)
    cands.sort(key=lambda c: -c[0])
    return cands


def _downsample(mask: np.ndarray, size: int):
    f = min(1.0, size / max(mask.shape))
    h, w = max(1, int(mask.shape[0] * f)), max(1, int(mask.shape[1] * f))
    return np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).resize((w, h), Image.BOX)) > 12, f


def _refine(dt, pts, p, shape):
    from scipy import optimize
    p = np.array(p, dtype=float)
    a0 = abs(p[0]), abs(p[2])
    for cap in (12.0, 5.0, 3.0):
        f0 = _cost_fn(dt, pts, cap)

        def f(q, f0=f0, cap=cap):
            # keep the scale near the global-search result: a collapsing scale would put every
            # GXT point on one short stretch of line and look like a perfect match
            dev = max(abs(np.log(abs(q[0]) / a0[0] + 1e-12)), abs(np.log(abs(q[2]) / a0[1] + 1e-12)))
            return f0(q) + (cap * 10 * (dev - 0.3) if dev > 0.3 else 0.0)
        span = np.array([abs(p[0]) * 0.02, shape[1] * 0.01, abs(p[2]) * 0.02, shape[0] * 0.01])
        base = p.copy()
        r = optimize.minimize(lambda q: f(base + q * span), np.zeros(4), method="Nelder-Mead",
                              options={"xatol": 1e-3, "fatol": 1e-4, "maxiter": 1500,
                                       "initial_simplex": np.vstack([np.zeros(4), np.eye(4) * 0.8])})
        p = base + r.x * span
    return p


def _recall(line_pts, levels, use, p, tol=3.0):
    """Share of the picture's line pixels that lie on a (shown) GXT contour."""
    from scipy.spatial import cKDTree
    pts = np.vstack([levels[k] for k in use])
    x, y = _to_px(pts[:, 0], pts[:, 1], p)
    xy = np.c_[x, y]
    spacing = np.median(np.hypot(*np.diff(xy, axis=0).T)) if len(xy) > 1 else 1.0
    d, _ = cKDTree(xy).query(line_pts, distance_upper_bound=tol + spacing)
    return float(np.isfinite(d).mean())


def _level_match(dt, levels, p, tol=2.5):
    from scipy.ndimage import map_coordinates
    res = {}
    for lv, pts in levels.items():
        x, y = _to_px(pts[:, 0], pts[:, 1], p)
        inside = (x >= 0) & (y >= 0) & (x <= dt.shape[1] - 1) & (y <= dt.shape[0] - 1)
        if inside.mean() < 0.2:
            res[lv] = (0.0, np.array([1e3]))
            continue
        d = map_coordinates(dt, [y[inside], x[inside]], order=1)
        res[lv] = (float((d <= tol).mean()), d)
    return res


def fit_auto(rgb: np.ndarray, beams, sat_lon: float, projections=None, lines: str = "coloured",
             max_dim: int = 1400) -> ImageFit:
    """Align the GXT contours to the contour lines of the picture. Works when the picture is
    cropped, shows only some contour levels, or has its own aspect ratio."""
    from scipy import ndimage

    h0, w0 = rgb.shape[:2]
    scale = min(1.0, max_dim / max(h0, w0))
    img = rgb[..., :3]
    if scale < 1.0:
        img = np.asarray(Image.fromarray(img).resize((int(w0 * scale), int(h0 * scale)), Image.LANCZOS))
    mask = _main_cluster(line_mask(img, lines))
    if mask.sum() < 200:
        raise ValueError("no contour lines found in the image. Try another 'contour line colour' "
                         "setting, or align it with reference points")
    dt = ndimage.distance_transform_edt(~mask)
    # global search on a small copy, then a finer local search on a larger one
    cm, cs = _downsample(mask, 200)
    fm, fs = _downsample(mask, 400)
    c_corr, f_corr = _Correlator(cm), _Correlator(fm)
    ys, xs = np.nonzero(cm)
    ih, iw = np.ptp(ys) + 1, np.ptp(xs) + 1
    results = []
    ly, lx = np.nonzero(mask)
    pick = np.random.default_rng(1).choice(len(lx), min(6000, len(lx)), replace=False)
    line_pts = np.c_[lx[pick], ly[pick]].astype(float)
    for proj in projections or list(PROJECTIONS):
        levels = _contour_points(beams, proj, sat_lon)
        allpts = np.vstack(list(levels.values()))
        gw, gh = np.ptp(allpts[:, 0]), np.ptp(allpts[:, 1])
        s0 = min(iw / gw, ih / gh)
        r_bbox = (ih / gh) / (iw / gw)
        # aspect (y scale / x scale): 1 for equal-axis maps; plots are often stretched, and a
        # cropped picture makes the bounding-box estimate unreliable, so search a range.
        r_list = sorted({1.0, round(float(np.clip(r_bbox, 0.4, 2.5)), 3),
                         *np.round(np.geomspace(0.5, 2.0, 9), 3)})
        rng = np.random.default_rng(0)
        sub = {lv: pts[rng.choice(len(pts), min(1500, len(pts)), replace=False)] for lv, pts in levels.items()}
        coarse = _search(c_corr, {"all": np.vstack(list(sub.values()))}, s0 * np.geomspace(0.35, 2.8, 26), r_list)
        cands, seen = [], []
        for score, (ax, bx, ay, by), lv in coarse:
            key = np.array([np.log(ax), np.log(-ay / ax)])
            if any(np.all(np.abs(key - k) < [0.06, 0.08]) for k in seen):
                continue
            seen.append(key)
            r0 = -ay / ax
            fine = _search(f_corr, {"all": np.vstack(list(sub.values()))},
                           (ax / cs * fs) * np.geomspace(0.93, 1.07, 7), r0 * np.geomspace(0.92, 1.08, 5))
            if fine:
                cands.append(fine[0])
            if len(seen) >= 4:
                break
        cands.sort(key=lambda c: -c[0])
        tried = []
        for score, (ax, bx, ay, by), lv in cands:
            p = np.array([ax, bx, ay, by]) / fs                          # to fit-resolution pixels
            if any(np.allclose(p, q, rtol=0.03, atol=5) for q in tried):
                continue
            tried.append(p)
            m = _level_match(dt, sub, p, tol=4.0)
            best_lv = max(m, key=lambda k: m[k][0])
            use = [k for k in m if m[k][0] >= 0.5 * m[best_lv][0]] or [best_lv]
            p = _refine(dt, np.vstack([sub[k] for k in use]), p, mask.shape)
            m = _level_match(dt, sub, p)
            found = [k for k in m if m[k][0] >= 0.5]
            frac = float(np.mean(np.concatenate([m[k][1] for k in found]) <= 2.5)) if found else \
                max(v[0] for v in m.values())
            rec = _recall(line_pts, levels, found or list(levels), p)
            results.append((frac * rec + 0.01 * len(found), frac, proj, p, found, m, rec))
    top = max(r[0] for r in results)
    # near-ties: prefer the simpler projection (order of PROJECTIONS)
    _, frac, proj, p, found, m, rec = next(r for r in results if r[0] >= top - 0.01)
    fit = ImageFit(proj, (p[0] / scale, p[1] / scale, p[2] / scale, p[3] / scale), "auto")
    fit.plot_box = (lx.min() / scale, ly.min() / scale, (lx.max() + 1) / scale, (ly.max() + 1) / scale)
    fit.match_fraction = frac
    fit.coverage = rec
    if found:
        fit.median_px = float(np.median(np.concatenate([m[k][1] for k in found])) / scale)
    fit.levels_found = sorted((float(k) for k in found), reverse=True)
    if not fit.ok:
        fit.warnings.append("automatic alignment is uncertain: check the *_contour_fit_check.png "
                            "image and, if the magenta GXT contours do not sit on the picture's "
                            "contours, enter reference points instead")
    return fit


def fit_manual(points: list[tuple[float, float, float, float]], projection: str, sat_lon: float) -> ImageFit:
    """points: (pixel x, pixel y, lon, lat), at least two with different x and y."""
    if len(points) < 2:
        raise ValueError("give at least two reference points: pixel x, pixel y, lon, lat")
    a = np.array(points, dtype=float)
    u, v = project(a[:, 2], a[:, 3], projection, sat_lon)
    if np.ptp(u) < 1e-6 or np.ptp(v) < 1e-6:
        raise ValueError("reference points must differ in both longitude and latitude")
    ax, bx = np.polyfit(u, a[:, 0], 1)
    ay, by = np.polyfit(v, a[:, 1], 1)
    fit = ImageFit(projection, (ax, bx, ay, by), "manual")
    if len(points) > 2:
        rx = a[:, 0] - (ax * u + bx)
        ry = a[:, 1] - (ay * v + by)
        fit.median_px = float(np.median(np.hypot(rx, ry)))
    return fit


# ---------------------------------------------------------------- labels

def _poly_centroid(x, y):
    x2, y2 = np.roll(x, -1), np.roll(y, -1)
    cr = x * y2 - x2 * y
    a = cr.sum() / 2
    if abs(a) < 1e-12:
        return float(np.mean(x)), float(np.mean(y)), 0.0
    return float(((x + x2) * cr).sum() / (6 * a)), float(((y + y2) * cr).sum() / (6 * a)), abs(a)


def label_positions(beams, fit: ImageFit, sat_lon: float, edge_level_db: float = -5.0,
                    image_size: tuple[int, int] | None = None):
    """Pixel position and size for each beam label: centre of the beam's innermost contour,
    size from the beam's edge-of-coverage contour. A beam cut off by the edge of the plot gets
    its label in the visible part of its coverage; a beam not visible at all gets none."""
    from matplotlib.path import Path
    box = fit.plot_box or (0, 0, *(image_size or (1e9, 1e9)))
    if image_size:
        box = (max(box[0], 0), max(box[1], 0), min(box[2], image_size[0]), min(box[3], image_size[1]))
    out, hidden = [], []
    for b in beams:
        inner = max(b.contours, key=lambda c: c.level_db)
        u, v = project(inner.lon, inner.lat, fit.projection, sat_lon)
        x, y = _to_px(u, v, fit.params)
        cx, cy, _ = _poly_centroid(x, y)
        edge = min(b.contours, key=lambda c: abs(c.level_db - edge_level_db))
        u, v = project(edge.lon, edge.lat, fit.projection, sat_lon)
        ex, ey = _to_px(u, v, fit.params)
        _, _, area = _poly_centroid(ex, ey)
        r = float(np.sqrt(area / np.pi))
        m = 0.15 * r                                  # keep the label a little inside the plot
        if not (box[0] + m <= cx <= box[2] - m and box[1] + m <= cy <= box[3] - m):
            gx, gy = np.meshgrid(np.linspace(ex.min(), ex.max(), 60), np.linspace(ey.min(), ey.max(), 60))
            gx, gy = gx.ravel(), gy.ravel()
            ok = Path(np.c_[ex, ey]).contains_points(np.c_[gx, gy])
            ok &= (gx >= box[0] + m) & (gx <= box[2] - m) & (gy >= box[1] + m) & (gy <= box[3] - m)
            if ok.sum() < 30:
                hidden.append(b.number)
                continue
            vis = ok.mean()
            cx, cy = float(gx[ok].mean()), float(gy[ok].mean())
            r *= float(np.clip(np.sqrt(vis), 0.4, 1.0))  # smaller label in a partial beam
        out.append((b, cx, cy, r))
    return out, hidden


def _font(size: int):
    try:
        from matplotlib import font_manager
        return ImageFont.truetype(font_manager.findfont("DejaVu Sans:bold"), size)
    except Exception:  # pragma: no cover - font missing
        return ImageFont.load_default()


def draw_numbers(img: Image.Image, labels, fmt: str = "{n}", color: str = "#000000",
                 halo: str = "#FFFFFF", size_factor: float = 0.45) -> Image.Image:
    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    for b, x, y, r in labels:
        size = int(np.clip(size_factor * r, 10, 400))
        text = fmt.format(n=b.number, gxt=b.gxt_id)
        d.text((x, y), text, font=_font(size), fill=color, anchor="mm",
               stroke_width=max(1, size // 9), stroke_fill=halo)
    return out


def draw_check(img: Image.Image, beams, fit: ImageFit, sat_lon: float, labels) -> Image.Image:
    """Faded image with the GXT contours drawn on top in magenta, to judge the alignment."""
    base = Image.blend(img.convert("RGB"), Image.new("RGB", img.size, "white"), 0.55)
    d = ImageDraw.Draw(base)
    lw = max(1, int(min(img.size) / 700))
    for b in beams:
        for c in b.contours:
            u, v = project(c.lon, c.lat, fit.projection, sat_lon)
            x, y = _to_px(u, v, fit.params)
            pts = list(zip(x.tolist(), y.tolist()))
            d.line(pts + pts[:1], fill="#E000E0", width=lw)
    for b, x, y, r in labels:
        size = int(np.clip(0.35 * r, 10, 300))
        d.text((x, y), f"{b.number} [B{b.gxt_id}]", font=_font(size), fill="#000000", anchor="mm",
               stroke_width=max(1, size // 9), stroke_fill="#FFFFFF")
    lines = [f"{fit.method} alignment, projection: {fit.projection}",
             (f"{fit.match_fraction:.0%} of GXT contour points on an image line"
              if fit.method == "auto" else "reference points")
             + (f", median offset {fit.median_px:.1f} px" if np.isfinite(fit.median_px) else ""),
             "magenta = GXT contours; label = new number [GXT Bn]"]
    fs = max(10, int(min(img.size) / 60))
    for k, t in enumerate(lines):
        d.text((8, 6 + k * fs * 1.3), t, font=_font(fs), fill="#B00020" if k < 2 else "#000000",
               stroke_width=2, stroke_fill="#FFFFFF")
    return base


# ---------------------------------------------------------------- driver

def number_image(image_path: str, beams, sat_lon: float, out_dir: str, stem: str,
                 opts: dict | None = None, log=lambda *a: None) -> dict:
    """Align the image, write <stem>_numbered_contours.<ext> and <stem>_contour_fit_check.png."""
    opts = opts or {}
    img = Image.open(image_path)
    img.load()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if img.mode == "RGBA":                       # flatten transparency onto white
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.split()[3])
        img = bg
    rgb = np.asarray(img)
    proj = opts.get("projection", "auto")
    pts = opts.get("reference_points") or []
    if pts:
        fit = fit_manual([tuple(map(float, p)) for p in pts], "lonlat" if proj == "auto" else proj, sat_lon)
    else:
        fit = fit_auto(rgb, beams, sat_lon, None if proj == "auto" else [proj],
                       opts.get("line_colour", "coloured"))
    labels, hidden = label_positions(beams, fit, sat_lon, float(opts.get("edge_level_db", -5)), img.size)
    if hidden:
        fit.warnings.append("beam(s) " + ", ".join(map(str, hidden)) + " are outside the picture: not numbered")
    fmt = opts.get("label_format", "{n}")
    numbered = draw_numbers(img, labels, fmt, opts.get("label_colour", "#000000"),
                            opts.get("halo_colour", "#FFFFFF"), float(opts.get("label_size", 0.45)))
    ext = os.path.splitext(image_path)[1].lower()
    ext = ".jpg" if ext in (".jpg", ".jpeg") else ".png"
    paths = {"numbered": os.path.join(out_dir, f"{stem}_numbered_contours{ext}"),
             "check": os.path.join(out_dir, f"{stem}_contour_fit_check.png")}
    if ext == ".jpg":
        numbered.save(paths["numbered"], quality=95, subsampling=0)
        # Visio embeds a PNG copy for crisp text
        paths["numbered_png"] = os.path.join(out_dir, f"{stem}_numbered_contours.png")
        numbered.save(paths["numbered_png"])
    else:
        numbered.save(paths["numbered"])
    draw_check(img, beams, fit, sat_lon, labels).save(paths["check"])
    log(f"[IMG] {os.path.basename(image_path)}: {fit.method} alignment, projection {fit.projection}"
        + (f", {fit.match_fraction:.0%} of GXT contour points matched (levels "
           + ", ".join(f"{lv:g}" for lv in fit.levels_found) + " dB)" if fit.method == "auto" else ""))
    for w in fit.warnings:
        log(f"[IMG] WARNING: {w}")
    return {"fit": fit, "paths": paths, "size": img.size}
