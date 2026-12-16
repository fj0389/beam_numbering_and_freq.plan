"""Parser for ITU GIMS GXT antenna-pattern files.

A GXT file holds one or more diagrams. Each diagram has boresight sections
([B1], [B2], ...) with a peak level ("gain=", which may be gain in dBi, EIRP in
dBW or G/T in dB/K) and a position "p=lon;lat", followed by contour sections
([C1], [C2], ...) with a level relative to the peak ("gain=-3") and a closed
polygon of lon;lat points.

Contour sections do not name the beam they belong to, so each contour is
assigned to the boresight it encloses; when it encloses several (or none),
the nearest boresight to the contour centroid wins.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Contour:
    level_db: float          # relative to the beam peak (e.g. -3)
    lon: np.ndarray
    lat: np.ndarray


@dataclass
class Beam:
    number: int              # 1-based number from the [Bn] section
    peak_db: float           # absolute peak level (dBi, dBW or dB/K)
    lon0: float
    lat0: float
    contours: list[Contour] = field(default_factory=list)
    gxt_id: int = 0          # original [Bn] number in the file

    @property
    def name(self) -> str:
        return f"B{self.number}"


@dataclass
class GxtFile:
    path: str
    header: dict
    beams: list[Beam]

    @property
    def sat_longitude(self) -> float | None:
        v = self.header.get("long_nom")
        return float(v) if v not in (None, "") else None


_SECTION = re.compile(r"^\[(.+?)\]\s*$")


def _parse_point(text: str) -> tuple[float, float]:
    a, b = text.split(";")
    return float(a), float(b)


def _point_in_polygon(x: float, y: float, px: np.ndarray, py: np.ndarray) -> bool:
    inside = False
    n = len(px)
    j = n - 1
    for i in range(n):
        if (py[i] > y) != (py[j] > y):
            xi = (px[j] - px[i]) * (y - py[i]) / (py[j] - py[i]) + px[i]
            if x < xi:
                inside = not inside
        j = i
    return inside


NUMBERING_RULES = {
    "contour_order": "ascending contour order in the GXT file",
    "boresight": "GXT [Bn] numbers",
    "rows": "geographic rows: north to south, west to east in each row",
    "snake": "geographic rows, alternating direction (snake)",
    "columns": "geographic columns: west to east, north to south in each column",
    "custom": "custom order of GXT [Bn] numbers",
}


def _beam_radius_deg(b: "Beam") -> float:
    c = min(b.contours, key=lambda c: c.level_db)
    return 0.25 * ((c.lon.max() - c.lon.min()) + (c.lat.max() - c.lat.min()))


def _geo_lines(beams: list["Beam"], along: str) -> list[list["Beam"]]:
    """Group beams into rows (along='lat') or columns (along='lon') of similar position."""
    if not beams:
        return []
    tol = 0.6 * float(np.median([_beam_radius_deg(b) for b in beams]))
    key = (lambda b: -b.lat0) if along == "lat" else (lambda b: b.lon0)
    lines, last = [], None
    for b in sorted(beams, key=key):
        if last is None or key(b) - last > tol:
            lines.append([])
        lines[-1].append(b)
        last = key(b)
    return lines


def renumber(beams: list["Beam"], rule: str, custom: list[int] | None = None) -> list["Beam"]:
    """Renumber beams 1..N by rule (see NUMBERING_RULES); returns them sorted by new number.
    'custom' lists GXT [Bn] numbers in the wanted order (beam 1 first)."""
    if rule in ("rows", "snake"):
        order = []
        for k, row in enumerate(_geo_lines(beams, "lat")):
            row.sort(key=lambda b: b.lon0, reverse=(rule == "snake" and k % 2 == 1))
            order += row
    elif rule == "columns":
        order = []
        for col in _geo_lines(beams, "lon"):
            order += sorted(col, key=lambda b: -b.lat0)
    elif rule == "custom":
        ids = [int(x) for x in (custom or [])]
        have = sorted(b.gxt_id for b in beams)
        if sorted(ids) != have:
            missing = sorted(set(have) - set(ids))
            extra = sorted(set(ids) - set(have))
            dup = sorted({x for x in ids if ids.count(x) > 1})
            raise ValueError("custom beam order must list every GXT beam [B1..B%d] exactly once"
                             % len(have) + (f"; missing {missing}" if missing else "")
                             + (f"; not in file {extra}" if extra else "") + (f"; repeated {dup}" if dup else ""))
        by_id = {b.gxt_id: b for b in beams}
        order = [by_id[i] for i in ids]
    elif rule == "boresight":
        order = sorted(beams, key=lambda b: b.gxt_id)
    else:
        raise ValueError(f"unknown beam numbering '{rule}'; use one of {', '.join(NUMBERING_RULES)}")
    for k, b in enumerate(order, 1):
        b.number = k
    return order


def parse_gxt(path: str, numbering: str = "contour_order", custom_order: list[int] | None = None) -> GxtFile:
    """numbering: one of NUMBERING_RULES. 'contour_order' numbers beams 1..N in the order their
    contours appear; 'boresight' keeps the [Bn] section numbers; 'rows' / 'snake' / 'columns'
    number by geographic position; 'custom' uses custom_order (GXT [Bn] numbers)."""
    sections: list[tuple[str, dict, list]] = []
    current = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            m = _SECTION.match(line)
            if m:
                current = (m.group(1).strip(), {}, [])
                sections.append(current)
                continue
            if current is None or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip()
            if re.fullmatch(r"p\d+", key):
                current[2].append(_parse_point(val))
            else:
                current[1][key] = val

    header: dict = {}
    beams: dict[int, Beam] = {}
    contours: list[Contour] = []
    for name, kv, pts in sections:
        if re.fullmatch(r"B\d+", name):
            lon, lat = _parse_point(kv["p"])
            n = int(name[1:])
            beams[n] = Beam(n, float(kv.get("gain", 0.0)), lon, lat)
        elif re.fullmatch(r"C\d+", name):
            if len(pts) < 3:
                continue
            arr = np.array(pts, dtype=float)
            contours.append(Contour(float(kv.get("gain", 0.0)), arr[:, 0], arr[:, 1]))
        else:
            header.update(kv)

    if not beams:
        raise ValueError(f"{path}: no boresight sections ([B1], [B2], ...) found")

    blist = [beams[k] for k in sorted(beams)]
    for c in contours:
        inside = [b for b in blist if _point_in_polygon(b.lon0, b.lat0, c.lon, c.lat)]
        cx, cy = c.lon.mean(), c.lat.mean()
        pool = inside if inside else blist
        owner = min(pool, key=lambda b: (b.lon0 - cx) ** 2 + (b.lat0 - cy) ** 2)
        owner.contours.append(c)
    first_contour = {}
    for ci, c in enumerate(contours):
        for b in blist:
            if any(x is c for x in b.contours):
                first_contour.setdefault(b.number, ci)
    for b in blist:
        b.contours.sort(key=lambda c: -c.level_db)
        if not b.contours:
            raise ValueError(f"{path}: beam {b.name} has no contours")
        b.gxt_id = b.number
    if numbering == "contour_order":
        # Beam 1 = beam owning the first contour group in the file, beam 2 the next, ...
        blist.sort(key=lambda b: first_contour[b.number])
        for k, b in enumerate(blist, 1):
            b.number = k
    elif numbering in NUMBERING_RULES:
        blist = renumber(blist, numbering, custom_order)
    else:
        raise ValueError(f"unknown beam numbering '{numbering}'; use one of {', '.join(NUMBERING_RULES)}")
    return GxtFile(path, header, blist)
