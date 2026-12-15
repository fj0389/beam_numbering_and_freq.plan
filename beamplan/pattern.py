"""Beam gain model built from GXT contours.

Gains are modelled in the satellite's angular frame (direction cosines seen
from the GEO position), which is the frame an antenna pattern actually lives
in. For each beam and each direction phi around its boresight we know the
radius at which the pattern reaches each contour level (-1, -3, -5, -7 dB...).
The relative gain at any point is interpolated linearly in r^2 between those
knots (a parabolic main lobe, like a real Bessel/Gaussian beam near its peak).

Beyond the outermost contour (default, contour-only mode) the beam is treated as
contributing nothing, so C/I comes only from the GXT contour values. Optionally,
a sidelobe floor can be given: the roll-off is then extrapolated with a fitted
parabola down to that floor.
"""
from __future__ import annotations

import numpy as np

from .gxt import Beam

R_EARTH = 6378.137
R_GEO = 42164.0
N_PHI = 720


def to_sat_angles(lon, lat, sat_lon: float):
    """Earth lon/lat (deg) -> angles (deg) seen from a GEO satellite at sat_lon."""
    lon = np.radians(np.asarray(lon, dtype=float) - sat_lon)
    lat = np.radians(np.asarray(lat, dtype=float))
    x = R_EARTH * np.cos(lat) * np.cos(lon) - R_GEO
    y = R_EARTH * np.cos(lat) * np.sin(lon)
    z = R_EARTH * np.sin(lat)
    d = np.sqrt(x * x + y * y + z * z)
    return np.degrees(np.arcsin(y / d)), np.degrees(np.arcsin(z / d))


def _ray_radius(px: np.ndarray, py: np.ndarray, phis: np.ndarray) -> np.ndarray:
    """Distance from the origin to a closed polygon along each ray angle (outermost hit)."""
    ax, ay = px, py
    bx, by = np.roll(px, -1), np.roll(py, -1)
    ex, ey = bx - ax, by - ay
    dx, dy = np.cos(phis)[:, None], np.sin(phis)[:, None]
    den = dx * ey - dy * ex
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (ax * ey - ay * ex) / den          # distance along ray
        s = (ax * dy - ay * dx) / den          # position along edge
    ok = (np.abs(den) > 1e-15) & (t > 0) & (s >= 0) & (s <= 1)
    t = np.where(ok, t, np.nan)
    r = np.nanmax(t, axis=1)
    # Rays that miss (boresight outside a contour, rare): fall back to mean radius.
    if np.isnan(r).any():
        r = np.where(np.isnan(r), np.nanmean(r) if not np.isnan(r).all() else np.hypot(px, py).mean(), r)
    return r


class BeamModel:
    def __init__(self, beam: Beam, sat_lon: float, sidelobe_floor_db: float | None = None):
        self.beam = beam
        self.peak = beam.peak_db
        self.floor = sidelobe_floor_db
        self.u0, self.v0 = (float(a) for a in to_sat_angles(beam.lon0, beam.lat0, sat_lon))
        self.phis = np.linspace(-np.pi, np.pi, N_PHI, endpoint=False)
        levels, radii = [], []
        for c in beam.contours:
            u, v = to_sat_angles(c.lon, c.lat, sat_lon)
            radii.append(_ray_radius(u - self.u0, v - self.v0, self.phis))
            levels.append(c.level_db)
        order = np.argsort(levels)[::-1]                     # -1, -3, -5, ...
        self.levels = np.array(levels)[order]
        r2 = np.array(radii)[order] ** 2                     # (n_levels, N_PHI)
        # Enforce monotonic radii so interpolation is well defined.
        r2 = np.maximum.accumulate(r2, axis=0) + 1e-12 * np.arange(len(levels))[:, None]
        self.r2 = r2
        # Per-direction parabola L = -a r^2 through the knots (least squares through origin).
        self.a = -(self.levels[:, None] * r2).sum(0) / (r2 ** 2).sum(0)

    def rel_gain(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        du, dv = u - self.u0, v - self.v0
        rr2 = du * du + dv * dv
        idx = np.round((np.arctan2(dv, du) + np.pi) / (2 * np.pi) * N_PHI).astype(int) % N_PHI
        knots_r2 = self.r2[:, idx]                           # (n_levels, n_pts)
        out = -self.a[idx] * rr2                             # extrapolation default
        prev_r2 = np.zeros_like(rr2)
        prev_g = np.zeros_like(rr2)
        done = np.zeros(rr2.shape, dtype=bool)
        for k, lev in enumerate(self.levels):
            kr2 = knots_r2[k]
            sel = (~done) & (rr2 <= kr2)
            frac = (rr2[sel] - prev_r2[sel]) / (kr2[sel] - prev_r2[sel])
            out[sel] = prev_g[sel] + frac * (lev - prev_g[sel])
            done |= sel
            prev_r2, prev_g = kr2, np.full_like(rr2, lev)
        # Outside the last contour: continue from the outermost knot with the fitted slope,
        # never rising above the outermost level.
        far = ~done
        if self.floor is None:
            # Contour-only mode: no data beyond the outermost contour -> no contribution there.
            out[far] = -np.inf
            return out
        out[far] = np.minimum(self.levels[-1], self.levels[-1] - self.a[idx][far] * (rr2[far] - prev_r2[far]))
        return np.maximum(out, self.floor)

    def abs_gain(self, u, v):
        return self.peak + self.rel_gain(u, v)
