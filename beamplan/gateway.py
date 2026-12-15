"""Gateway (feeder-link) frequency plan and gateway site proposal.

Bent-pipe payload: every TWTA channel of the user plan must also be carried on the feeder link.
  FWD: gateway uplink  -> satellite -> user downlink   (FWD TWTA blocks go on the GW uplink)
  RTN: user uplink     -> satellite -> gateway downlink (RTN TWTA blocks go on the GW downlink)

Each TWTA channel is moved as one block: for a shared TWTA that is both beams plus the spacing
between them. Blocks are packed into (gateway, polarisation) slots inside the gateway band,
with a user-set guard between blocks. The tool finds the smallest number of active gateways
(the same count must carry FWD and RTN), compares dual- and single-polarisation use and picks
the better (fewer gateways, then more spare spectrum), unless the user fixes the choice.
RTN blocks are put on the gateway that already serves their beams in FWD where possible.

When the gateway band overlaps the user-beam band (Ka FSS), gateway sites are proposed outside
every user-beam GXT contour, a minimum distance from contour edges and from each other, closest
to the coverage centre. Spare gateways are included in the site proposal only.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

BAND_DEFAULTS = {
    "Ka": {"uplink": [(27.5, 30.0)], "downlink": [(17.7, 20.2)]},
    "QV": {"uplink": [(47.2, 50.2), (50.4, 51.4)], "downlink": [(37.5, 42.5)]},
}
R_EARTH_KM = 6371.0


@dataclass
class GwConfig:
    band: str = "Ka"
    uplink: list[tuple[float, float]] | None = None      # GHz ranges, FWD feeder
    downlink: list[tuple[float, float]] | None = None    # GHz ranges, RTN feeder
    pol_mode: str = "auto"                                # auto | dual | single
    polarizations: tuple[str, str] = ("RHCP", "LHCP")
    guard_mhz: float = 0.0
    n_spare: int = 1
    min_separation_km: float = 500.0
    edge_buffer_km: float = 100.0
    search_margin_deg: float = 6.0
    candidate_sites: list[dict] | None = None             # [{name, lat, lon}]

    def ranges(self, which: str) -> list[tuple[float, float]]:
        r = self.uplink if which == "uplink" else self.downlink
        if not r:
            if self.band not in BAND_DEFAULTS:
                raise ValueError(f"gateway: give {which} ranges for band '{self.band}'")
            r = BAND_DEFAULTS[self.band][which]
        return sorted((float(a), float(b)) for a, b in r)


@dataclass
class Block:
    direction: str            # FWD | RTN
    twta: str
    beams: list[int]
    width_mhz: float
    user_start_ghz: float
    user_stop_ghz: float
    beam_offsets: list[tuple[int, float, float]]   # (beam, start, stop) MHz inside the block


@dataclass
class Placed:
    block: Block
    gw: int
    pol: str
    f_start_ghz: float

    @property
    def f_stop_ghz(self) -> float:
        return self.f_start_ghz + self.block.width_mhz / 1000


@dataclass
class FeederPlan:
    direction: str            # FWD (GW uplink) | RTN (GW downlink)
    link: str                 # "GW uplink" | "GW downlink"
    ranges: list[tuple[float, float]]
    placed: list[Placed]
    capacity_per_slot_mhz: float


@dataclass
class Site:
    name: str
    lat: float
    lon: float
    role: str                 # active | spare
    nearest_beam: int | None
    edge_distance_km: float
    on_land: bool | None
    note: str = ""


@dataclass
class GatewayPlan:
    cfg: GwConfig
    n_active: int
    pol_mode_used: str        # dual | single
    pols_used: list[str]
    feeders: dict[str, FeederPlan]
    options: list[dict]       # comparison of dual / single
    beam_gw: dict[str, dict[int, int]]   # direction -> beam -> gateway
    mismatched_beams: list[int]
    sites: list[Site] = field(default_factory=list)
    shares_user_band: bool = False
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- packing

def blocks_from_plan(plan) -> list[Block]:
    out = []
    for t in plan.twtas:
        offs = []
        for a in plan.assignments:
            if a.twta == t.name:
                offs.append((a.beam, round((a.f_start_ghz - t.f_start_ghz) * 1000, 6),
                             round((a.f_stop_ghz - t.f_start_ghz) * 1000, 6)))
        out.append(Block(plan.cfg.name, t.name, list(t.beams),
                         round((t.f_stop_ghz - t.f_start_ghz) * 1000, 6),
                         t.f_start_ghz, t.f_stop_ghz, sorted(offs, key=lambda o: o[1])))
    return out


def _fit(widths: list[float], ranges, guard: float):
    """First-fit of block widths (MHz, in the given order) into GHz ranges. Starts or None."""
    cursors = [a * 1000 for a, _ in ranges]
    ends = [b * 1000 for _, b in ranges]
    first = [True] * len(ranges)
    starts = []
    for w in widths:
        for s in range(len(ranges)):
            st = cursors[s] + (0 if first[s] else guard)
            if st + w <= ends[s] + 1e-6:
                starts.append(st / 1000)
                cursors[s] = st + w
                first[s] = False
                break
        else:
            return None
    return starts


def _pack(blocks: list[Block], n_gw: int, pols: list[str], ranges, guard: float,
          preferred: dict[str, int] | None = None):
    slots = [(g, p) for g in range(1, n_gw + 1) for p in pols]
    content: dict[tuple, list[Block]] = {s: [] for s in slots}
    load = {s: 0.0 for s in slots}
    for b in sorted(blocks, key=lambda b: -b.width_mhz):
        pref = preferred.get(b.twta) if preferred else None
        order = sorted(slots, key=lambda s: (s[0] != pref, load[s], s[0], pols.index(s[1])))
        for s in order:
            trial = sorted(content[s] + [b], key=lambda x: -x.width_mhz)
            if _fit([x.width_mhz for x in trial], ranges, guard) is not None:
                content[s].append(b)
                load[s] += b.width_mhz
                break
        else:
            return None
    placed = []
    for (g, p), bl in content.items():
        bl = sorted(bl, key=lambda x: -x.width_mhz)
        starts = _fit([x.width_mhz for x in bl], ranges, guard)
        # present blocks in frequency order
        for st, b in sorted(zip(starts, bl), key=lambda z: z[0]):
            placed.append(Placed(b, g, p, round(st, 6)))
    return placed


def _min_gateways(blocks, pols, ranges, guard, direction):
    if not blocks:
        return 0
    cap = sum(b - a for a, b in ranges) * 1000
    widest = max(b.width_mhz for b in blocks)
    if widest > max(b - a for a, b in ranges) * 1000 + 1e-6:
        raise ValueError(f"gateway {direction}: a {widest:g} MHz TWTA block does not fit in any "
                         f"gateway frequency range")
    total = sum(b.width_mhz for b in blocks)
    n = max(1, math.ceil(total / (cap * len(pols)) - 1e-9))
    while n <= len(blocks):
        if _pack(blocks, n, pols, ranges, guard) is not None:
            return n
        n += 1
    raise ValueError(f"gateway {direction}: blocks cannot be packed")


def _margin(placed: list[Placed], n_gw, pols, ranges, guard) -> float:
    cap = sum(b - a for a, b in ranges) * 1000
    used = {(g, p): 0.0 for g in range(1, n_gw + 1) for p in pols}
    cnt = {k: 0 for k in used}
    for x in placed:
        used[(x.gw, x.pol)] += x.block.width_mhz
        cnt[(x.gw, x.pol)] += 1
    return min(cap - u - max(c - 1, 0) * guard for (u, c) in zip(used.values(), cnt.values()))


def plan_feeders(cfg: GwConfig, fwd_plan, rtn_plan) -> GatewayPlan:
    up, down = cfg.ranges("uplink"), cfg.ranges("downlink")
    fwd_blocks = blocks_from_plan(fwd_plan) if fwd_plan else []
    rtn_blocks = blocks_from_plan(rtn_plan) if rtn_plan else []
    pols_all = list(cfg.polarizations)

    options = []
    for mode, pols in (("dual", pols_all), ("single", pols_all[:1])):
        n_f = _min_gateways(fwd_blocks, pols, up, cfg.guard_mhz, "uplink (FWD)")
        n_r = _min_gateways(rtn_blocks, pols, down, cfg.guard_mhz, "downlink (RTN)")
        n = max(n_f, n_r, 1)
        pf = _pack(fwd_blocks, n, pols, up, cfg.guard_mhz) or []
        beam_gw_f = {b: x.gw for x in pf for b in x.block.beams}
        pref = {}
        for b in rtn_blocks:
            votes = [beam_gw_f[k] for k in b.beams if k in beam_gw_f]
            if votes:
                pref[b.twta] = max(set(votes), key=votes.count)
        pr = _pack(rtn_blocks, n, pols, down, cfg.guard_mhz, pref) or []
        margin = min([_margin(pf, n, pols, up, cfg.guard_mhz)] * bool(pf)
                     + [_margin(pr, n, pols, down, cfg.guard_mhz)] * bool(pr) or [0.0])
        options.append({"mode": mode, "pols": pols, "n_gw": n, "n_fwd": n_f, "n_rtn": n_r,
                        "fwd": pf, "rtn": pr, "margin_mhz": margin})

    if cfg.pol_mode in ("dual", "single"):
        chosen = next(o for o in options if o["mode"] == cfg.pol_mode)
    else:
        chosen = min(options, key=lambda o: (o["n_gw"], -o["margin_mhz"]))

    beam_gw = {"FWD": {b: x.gw for x in chosen["fwd"] for b in x.block.beams},
               "RTN": {b: x.gw for x in chosen["rtn"] for b in x.block.beams}}
    mism = sorted(b for b in beam_gw["RTN"] if b in beam_gw["FWD"] and beam_gw["RTN"][b] != beam_gw["FWD"][b])
    feeders = {}
    if fwd_blocks:
        feeders["FWD"] = FeederPlan("FWD", "GW uplink", up, chosen["fwd"], sum(b - a for a, b in up) * 1000)
    if rtn_blocks:
        feeders["RTN"] = FeederPlan("RTN", "GW downlink", down, chosen["rtn"], sum(b - a for a, b in down) * 1000)

    def overlaps(r1, r2):
        return any(a < d and c < b for a, b in r1 for c, d in r2)
    shares = bool((rtn_plan and overlaps(up, rtn_plan.cfg.allowed_segments())) or
                  (fwd_plan and overlaps(down, fwd_plan.cfg.allowed_segments())))
    opts = [{k: o[k] for k in ("mode", "pols", "n_gw", "n_fwd", "n_rtn", "margin_mhz")} for o in options]
    return GatewayPlan(cfg, chosen["n_gw"], chosen["mode"], chosen["pols"], feeders, opts, beam_gw,
                       mism, shares_user_band=shares)


# ---------------------------------------------------------------- site proposal

def _gc_km(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dl = np.radians(np.asarray(lon2) - np.asarray(lon1))
    c = np.sin(p1) * np.sin(p2) + np.cos(p1) * np.cos(p2) * np.cos(dl)
    return R_EARTH_KM * np.arccos(np.clip(c, -1, 1))


def _land(lat, lon):
    try:
        from global_land_mask import globe
    except ImportError:
        return None
    return np.asarray(globe.is_land(np.asarray(lat), np.asarray(lon)))


def propose_sites(gp: GatewayPlan, beams_by_dir: dict[str, list]) -> list[Site]:
    """beams_by_dir: GXT beams (with contours) of the user patterns that share the GW band."""
    cfg = gp.cfg
    beams = [b for bl in beams_by_dir.values() for b in bl]
    if not beams:
        return []
    # Outermost contour of each beam = edge of where its pattern is known.
    edges = []
    for b in beams:
        c = min(b.contours, key=lambda c: c.level_db)
        edges.append((b.number, c))
    from .gxt import _point_in_polygon

    def evaluate(lat, lon):
        inside = [n for n, c in edges if _point_in_polygon(lon, lat, c.lon, c.lat)]
        dists = [(float(_gc_km(lat, lon, c.lat, c.lon).min()), n) for n, c in edges]
        d, n = min(dists)
        return inside, d, n

    n_total = gp.n_active + max(0, cfg.n_spare)
    roles = ["active"] * gp.n_active + ["spare"] * max(0, cfg.n_spare)
    clat = float(np.mean([b.lat0 for b in beams]))
    clon = float(np.mean([b.lon0 for b in beams]))
    chosen: list[Site] = []

    if cfg.candidate_sites:
        cands = []
        for s in cfg.candidate_sites:
            inside, d, n = evaluate(float(s["lat"]), float(s["lon"]))
            land = _land(float(s["lat"]), float(s["lon"]))
            ok = not inside and d >= cfg.edge_buffer_km
            cands.append((not ok, _gc_km(clat, clon, s["lat"], s["lon"]), s, inside, d, n,
                          None if land is None else bool(land)))
        cands.sort(key=lambda c: (c[0], c[1]))
        for bad, _, s, inside, d, n, land in cands:
            if len(chosen) >= n_total:
                break
            if any(_gc_km(s["lat"], s["lon"], x.lat, x.lon) < cfg.min_separation_km for x in chosen):
                continue
            note = (f"inside contour of beam(s) {', '.join(f'B{k}' for k in inside)}" if inside else
                    (f"only {d:.0f} km from a user-beam contour" if d < cfg.edge_buffer_km else ""))
            chosen.append(Site(str(s.get("name", f"Site{len(chosen) + 1}")), float(s["lat"]),
                               float(s["lon"]), roles[len(chosen)], n, round(d, 1), land, note))
    else:
        lats = np.concatenate([c.lat for _, c in edges])
        lons = np.concatenate([c.lon for _, c in edges])
        m = cfg.search_margin_deg
        glat, glon = np.meshgrid(np.arange(lats.min() - m, lats.max() + m, 0.25),
                                 np.arange(lons.min() - m, lons.max() + m, 0.25), indexing="ij")
        glat, glon = glat.ravel(), glon.ravel()
        inside_any = np.zeros(glat.shape, bool)
        dmin = np.full(glat.shape, np.inf)
        nearest = np.zeros(glat.shape, int)
        for n, c in edges:
            from matplotlib.path import Path
            inside_any |= Path(np.c_[c.lon, c.lat]).contains_points(np.c_[glon, glat])
            d = _gc_km(glat[:, None], glon[:, None], c.lat[None, :], c.lon[None, :]).min(1)
            closer = d < dmin
            nearest[closer] = n
            dmin = np.minimum(dmin, d)
        land = _land(glat, glon)
        ok = (~inside_any) & (dmin >= cfg.edge_buffer_km)
        if land is not None:
            ok &= land
        idx = np.flatnonzero(ok)
        order = idx[np.argsort(_gc_km(clat, clon, glat[idx], glon[idx]))]
        for i in order:
            if len(chosen) >= n_total:
                break
            if any(_gc_km(glat[i], glon[i], x.lat, x.lon) < cfg.min_separation_km for x in chosen):
                continue
            chosen.append(Site(f"GW{len(chosen) + 1}" if roles[len(chosen)] == "active" else
                               f"Spare{len(chosen) - gp.n_active + 1}",
                               round(float(glat[i]), 2), round(float(glon[i]), 2), roles[len(chosen)],
                               int(nearest[i]), round(float(dmin[i]), 1),
                               None if land is None else bool(land[i])))
    if len(chosen) < n_total:
        gp.warnings.append(f"only {len(chosen)} of {n_total} gateway sites satisfy the constraints; "
                           f"reduce the separation / edge buffer or widen the search margin")
    # Name active sites GW1..N in order; spares after.
    k = 0
    for s in chosen:
        if s.role == "active":
            k += 1
            if not cfg.candidate_sites:
                s.name = f"GW{k}"
    return chosen
