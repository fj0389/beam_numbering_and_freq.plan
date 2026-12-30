"""Country outlines for map backgrounds (Natural Earth 1:50m admin-0, public domain).

The outlines are bundled with the tool (resources/world_countries_50m.npz, simplified to
about 3 km), so no download or GIS library is needed.
"""
from __future__ import annotations

import os
from functools import lru_cache

import numpy as np

_FILE = os.path.join(os.path.dirname(__file__), "resources", "world_countries_50m.npz")

LAND = "#F2EFE4"
SEA = "#E4EEF7"
BORDER = "#A0A0A0"


@lru_cache(maxsize=1)
def _rings() -> list[np.ndarray]:
    if not os.path.exists(_FILE):
        return []
    z = np.load(_FILE)
    xy, off = z["xy"].astype(float), z["off"]
    return [xy[off[k]:off[k + 1]] for k in range(len(off) - 1)]


def _clip(poly: np.ndarray, x0, x1, y0, y1) -> np.ndarray:
    """Sutherland-Hodgman clip of a polygon to a rectangle."""
    def edge(pts, inside, cross):
        out = []
        n = len(pts)
        for k in range(n):
            p, q = pts[k - 1], pts[k]
            pin, qin = inside(p), inside(q)
            if qin:
                if not pin:
                    out.append(cross(p, q))
                out.append(q)
            elif pin:
                out.append(cross(p, q))
        return out

    def at_x(x):
        return lambda p, q: (x, p[1] + (q[1] - p[1]) * (x - p[0]) / (q[0] - p[0]))

    def at_y(y):
        return lambda p, q: (p[0] + (q[0] - p[0]) * (y - p[1]) / (q[1] - p[1]), y)

    pts = [tuple(p) for p in poly]
    for inside, cross in ((lambda p: p[0] >= x0, at_x(x0)), (lambda p: p[0] <= x1, at_x(x1)),
                          (lambda p: p[1] >= y0, at_y(y0)), (lambda p: p[1] <= y1, at_y(y1))):
        if not pts:
            break
        pts = edge(pts, inside, cross)
    return np.array(pts, dtype=float)


def countries(lon0: float, lon1: float, lat0: float, lat1: float) -> list[np.ndarray]:
    """Country polygons (lon, lat columns) clipped to the box."""
    out = []
    for r in _rings():
        if r[:, 0].max() < lon0 or r[:, 0].min() > lon1 or r[:, 1].max() < lat0 or r[:, 1].min() > lat1:
            continue
        c = _clip(r, lon0, lon1, lat0, lat1)
        if len(c) >= 3:
            out.append(c)
    return out
