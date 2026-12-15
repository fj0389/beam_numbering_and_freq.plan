"""Frequency/polarisation plan builder and optimiser.

Payload structure (per direction):
  * n_twta TWTAs, each with a maximum bandwidth.
  * If beams <= TWTAs every beam gets a dedicated TWTA. Otherwise beams are spread as
    evenly as possible (12 beams / 8 TWTAs -> 4 dedicated + 4 TWTAs shared by 2 beams).
  * Each TWTA carries beams of one polarisation; TWTAs are split between the two
    polarisations so that each polarisation carries half the beams.
  * Beams sharing a TWTA split its bandwidth: bw = (TWTA_BW - (k-1)*spacing) / k.
  * A TWTA's channel sits inside one of the user's allowed frequency ranges, aligned to the
    low or high edge of that range; the optimiser picks the range and edge.

The optimiser assigns beams to (polarisation, TWTA, slot) positions and picks the
TWTA alignments so that the worst aggregate C/I over all beams is maximised.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .ci import AggregateCI, weights


@dataclass
class DirectionConfig:
    name: str                       # "FWD" or "RTN"
    band_start_ghz: float
    band_stop_ghz: float
    n_twta: int
    twta_max_bw_mhz: float
    shared_spacing_mhz: float
    polarizations: tuple[str, str]
    twta_alignment: str = "auto"    # auto | low | high
    dedicated_bw_mhz: float | None = None   # override for beams on a dedicated TWTA
    bw_round_mhz: float = 0.0       # round beam bandwidth down to this raster (0 = off)
    dedicated_beams: list[int] = field(default_factory=list)   # beam numbers forced dedicated
    shared_beams: list[int] = field(default_factory=list)      # beam numbers forced onto shared TWTAs
    shared_bw_mode: str = "equal"   # equal: (TWTA_BW - spacing)/k ; user: shared_bw_mhz
    shared_bw_mhz: list | None = None   # [bw slot1, bw slot2] or one such list per shared TWTA
    fixed_pol: dict[int, str] | None = None                    # beam number -> pol
    segments: list[tuple[float, float]] | None = None          # allowed ranges (GHz); None = whole band

    def allowed_segments(self) -> list[tuple[float, float]]:
        segs = self.segments or [(self.band_start_ghz, self.band_stop_ghz)]
        return sorted((float(a), float(b)) for a, b in segs)


@dataclass
class Position:
    twta: int
    slot: int
    k: int          # beams on this TWTA
    pol: str
    bw_mhz: float
    offset_mhz: float = 0.0   # start of this slot relative to the TWTA channel start


@dataclass
class BeamAssignment:
    beam: int
    pol: str
    twta: str
    shared: bool
    slot: int
    f_start_ghz: float
    f_stop_ghz: float

    @property
    def bw_mhz(self) -> float:
        return round((self.f_stop_ghz - self.f_start_ghz) * 1000, 3)

    @property
    def fc_ghz(self) -> float:
        return (self.f_start_ghz + self.f_stop_ghz) / 2


@dataclass
class TwtaChannel:
    name: str
    pol: str
    f_start_ghz: float
    f_stop_ghz: float
    beams: list[int]


@dataclass
class DirectionPlan:
    cfg: DirectionConfig
    assignments: list[BeamAssignment]
    twtas: list[TwtaChannel]
    ci_agg: dict[int, float]
    pair_ci: np.ndarray
    weights: np.ndarray
    beam_numbers: list[int]
    warnings: list[str]
    separation: np.ndarray | None = None


def _floor_to(x: float, raster: float) -> float:
    return math.floor(x / raster + 1e-9) * raster if raster > 0 else x


def build_positions(cfg: DirectionConfig, n_beams: int, pol_counts: dict[str, int] | None = None):
    segs = cfg.allowed_segments()
    if any(b <= a for a, b in segs):
        raise ValueError(f"{cfg.name}: each frequency range must have stop above start")
    for (a0, b0), (a1, b1) in zip(segs, segs[1:]):
        if a1 < b0:
            raise ValueError(f"{cfg.name}: frequency ranges {a0}-{b0} and {a1}-{b1} GHz overlap")
    # A TWTA channel must sit inside one contiguous allowed range.
    band_mhz = max(b - a for a, b in segs) * 1000
    t = min(cfg.n_twta, n_beams)
    if t < 1:
        raise ValueError(f"{cfg.name}: need at least one TWTA")
    base, extra = divmod(n_beams, t)
    loads = sorted([base + 1] * extra + [base] * (t - extra), reverse=True)

    pols = list(cfg.polarizations)
    twta_pol: list[str] = []
    if pol_counts is None:
        tot = {p: 0 for p in pols}
        for ld in loads:
            p = min(pols, key=lambda q: (tot[q], pols.index(q)))
            twta_pol.append(p)
            tot[p] += ld
    else:
        # Split TWTAs so each polarisation carries exactly pol_counts[p] beams.
        need = dict(pol_counts)
        for ld in loads:
            p = max(pols, key=lambda q: (need[q] >= ld, need[q]))
            twta_pol.append(p)
            need[p] -= ld
        if any(v != 0 for v in need.values()):
            return None

    positions: list[Position] = []
    spans: list[float] = []
    user_bw = cfg.shared_bw_mhz
    per_twta = bool(user_bw) and isinstance(user_bw[0], (list, tuple))
    shared_idx = 0
    for ti, (k, p) in enumerate(zip(loads, twta_pol)):
        twta_bw = min(cfg.twta_max_bw_mhz, band_mhz)
        if k == 1:
            bws = [min(cfg.dedicated_bw_mhz or twta_bw, band_mhz)]
        elif cfg.shared_bw_mode == "user":
            if not user_bw:
                raise ValueError(f"{cfg.name}: shared_bw_mode 'user' needs shared_bw_mhz")
            if per_twta:
                if shared_idx >= len(user_bw):
                    raise ValueError(f"{cfg.name}: shared_bw_mhz lists {len(user_bw)} shared TWTAs, "
                                     f"the payload has more")
                bws = [float(x) for x in user_bw[shared_idx]]
            else:
                bws = [float(x) for x in user_bw]
            shared_idx += 1
            if len(bws) != k:
                raise ValueError(f"{cfg.name}: shared_bw_mhz gives {len(bws)} bandwidths but "
                                 f"{k} beams share each TWTA")
            need = sum(bws) + (k - 1) * cfg.shared_spacing_mhz
            if need > cfg.twta_max_bw_mhz + 1e-6:
                raise ValueError(f"{cfg.name}: shared bandwidths {bws} + spacing = {need:g} MHz "
                                 f"exceed the TWTA maximum {cfg.twta_max_bw_mhz:g} MHz")
        else:
            bws = [(twta_bw - (k - 1) * cfg.shared_spacing_mhz) / k] * k
        bws = [_floor_to(b, cfg.bw_round_mhz) for b in bws]
        if min(bws) <= 0:
            raise ValueError(f"{cfg.name}: shared spacing too large for the TWTA bandwidth")
        off = 0.0
        for s, bw in enumerate(bws):
            positions.append(Position(ti, s, k, p, bw, off))
            off += bw + cfg.shared_spacing_mhz
        spans.append(off - cfg.shared_spacing_mhz)
    return positions, spans, twta_pol


def channel_starts(cfg, spans):
    """Candidate start frequencies (GHz) for each TWTA channel: low- or high-aligned in every
    allowed range it fits into."""
    mode = cfg.twta_alignment
    out = []
    for sp in spans:
        span = sp / 1000
        c = []
        for a, b in cfg.allowed_segments():
            if span <= (b - a) + 1e-9:
                if mode in ("auto", "low"):
                    c.append(round(a, 9))
                if mode in ("auto", "high"):
                    c.append(round(b - span, 9))
        c = sorted(set(c))
        if not c:
            raise ValueError(f"{cfg.name}: a {sp:g} MHz TWTA channel does not fit in any allowed "
                             f"frequency range; widen a range or reduce TWTA/beam bandwidth")
        out.append(c)
    return out


def _freqs(cfg, positions, starts, align):
    lo = np.empty(len(positions))
    hi = np.empty(len(positions))
    for idx, pos in enumerate(positions):
        start = starts[pos.twta][align[pos.twta]]
        f0 = start + pos.offset_mhz / 1000
        lo[idx], hi[idx] = f0, f0 + pos.bw_mhz / 1000
    return lo, hi


def optimise(cfg: DirectionConfig, beam_numbers: list[int], agg: AggregateCI, xpd_db: float | None,
             iterations: int, restarts: int, seed: int, agg_full: AggregateCI | None = None,
             separation: np.ndarray | None = None) -> DirectionPlan:
    n = len(beam_numbers)
    warnings: list[str] = []
    pol_counts = None
    if cfg.fixed_pol:
        pol_counts = {p: sum(1 for b in beam_numbers if cfg.fixed_pol[b] == p) for p in cfg.polarizations}
    built = build_positions(cfg, n, pol_counts)
    if built is None:
        warnings.append(f"{cfg.name}: TWTA layout cannot follow the polarisation of the other "
                        f"direction; polarisation was optimised independently.")
        cfg.fixed_pol = None
        built = build_positions(cfg, n)
    positions, spans, twta_pol = built
    n_twta = len(spans)
    starts = channel_starts(cfg, spans)
    n_cand = np.array([len(c) for c in starts])

    # allowed[b, pos]: beam b may sit at position pos
    allowed = np.ones((n, n), dtype=bool)
    num_to_idx = {b: i for i, b in enumerate(beam_numbers)}
    for b in cfg.dedicated_beams:
        if b in num_to_idx:
            allowed[num_to_idx[b]] = [p.k == 1 for p in positions]
    for b in cfg.shared_beams:
        if b in num_to_idx:
            allowed[num_to_idx[b]] = [p.k > 1 for p in positions]
    if cfg.fixed_pol:
        for b, p in cfg.fixed_pol.items():
            if b in num_to_idx:
                allowed[num_to_idx[b]] &= [pos.pol == p for pos in positions]

    movable = n_cand > 1
    rng = np.random.default_rng(seed)

    def score(perm, align):
        lo, hi = _freqs(cfg, positions, starts, align)
        # perm[pos] = beam index at that position -> per-beam arrays
        pol = np.empty(n, dtype=object)
        blo, bhi = np.empty(n), np.empty(n)
        for pi, bi in enumerate(perm):
            pol[bi], blo[bi], bhi[bi] = positions[pi].pol, lo[pi], hi[pi]
        w = weights(pol, blo, bhi, xpd_db)
        ci = agg.per_beam(w)
        s = ci.min() + 0.02 * ci.mean() - 0.0001 * np.sort(ci)[:2].sum()
        if separation is not None:
            # When C/I is clean everywhere, prefer plans whose co-channel co-polar beams are
            # furthest apart (in beamwidths), which keeps margin against pattern uncertainty.
            co = w >= 1.0
            if co.any():
                s += 0.5 * separation[co].min() + 0.01 * separation[co].mean()
        return s, ci, w

    def random_feasible():
        for _ in range(2000):
            perm = -np.ones(n, dtype=int)
            free = list(range(n))
            ok = True
            for bi in sorted(range(n), key=lambda b: allowed[b].sum()):
                cands = [p for p in free if allowed[bi, p]]
                if not cands:
                    ok = False
                    break
                p = cands[rng.integers(len(cands))]
                perm[p] = bi
                free.remove(p)
            if ok:
                return perm
        raise ValueError(f"{cfg.name}: constraints (dedicated beams / polarisation) cannot be met")

    def init_align():
        return np.array([rng.integers(k) for k in n_cand])

    best = None
    for _ in range(max(1, restarts)):
        perm, align = random_feasible(), init_align()
        cur, _, _ = score(perm, align)
        t0 = 3.0
        for it in range(iterations):
            temp = t0 * (1 - it / iterations) + 1e-3
            p2, a2 = perm.copy(), align.copy()
            if movable.any() and rng.random() < 0.15:
                t = rng.choice(np.flatnonzero(movable))
                a2[t] = (a2[t] + 1 + rng.integers(n_cand[t] - 1)) % n_cand[t]
            else:
                i, j = rng.choice(n, 2, replace=False)
                if not (allowed[p2[i], j] and allowed[p2[j], i]):
                    continue
                p2[i], p2[j] = p2[j], p2[i]
            s, _, _ = score(p2, a2)
            if s >= cur or rng.random() < math.exp((s - cur) / temp):
                perm, align, cur = p2, a2, s
        # Final hill-climb over every swap / flip.
        improved = True
        while improved:
            improved = False
            for i in range(n):
                for j in range(i + 1, n):
                    if not (allowed[perm[i], j] and allowed[perm[j], i]):
                        continue
                    p2 = perm.copy()
                    p2[i], p2[j] = p2[j], p2[i]
                    s, _, _ = score(p2, align)
                    if s > cur + 1e-9:
                        perm, cur, improved = p2, s, True
            for t in np.flatnonzero(movable):
                for k in range(n_cand[t]):
                    if k == align[t]:
                        continue
                    a2 = align.copy()
                    a2[t] = k
                    s, _, _ = score(perm, a2)
                    if s > cur + 1e-9:
                        align, cur, improved = a2, s, True
        if best is None or cur > best[0]:
            best = (cur, perm.copy(), align.copy())

    _, perm, align = best
    _, ci, w = score(perm, align)
    if agg_full is not None:            # exact evaluation over every coverage point
        ci = agg_full.per_beam(w)
    lo, hi = _freqs(cfg, positions, starts, align)

    # Name TWTAs per polarisation in frequency order for a readable plan.
    twta_beams: dict[int, list[int]] = {t: [] for t in range(n_twta)}
    for pi, bi in enumerate(perm):
        twta_beams[positions[pi].twta].append(pi)
    order = sorted(range(n_twta), key=lambda t: (cfg.polarizations.index(twta_pol[t]),
                                                 -len(twta_beams[t]), lo[twta_beams[t][0]]))
    tname = {t: f"{cfg.name}-T{r + 1}" for r, t in enumerate(order)}
    assigns, twtas = [], []
    for t in order:
        pis = sorted(twta_beams[t], key=lambda pi: positions[pi].slot)
        for pi in pis:
            pos = positions[pi]
            assigns.append(BeamAssignment(beam_numbers[perm[pi]], pos.pol, tname[t], pos.k > 1,
                                          pos.slot + 1, round(lo[pi], 6), round(hi[pi], 6)))
        twtas.append(TwtaChannel(tname[t], twta_pol[t], round(lo[pis[0]], 6), round(hi[pis[-1]], 6),
                                 [beam_numbers[perm[pi]] for pi in pis]))
    ci_agg = {beam_numbers[i]: float(ci[i]) for i in range(n)}
    return DirectionPlan(cfg, assigns, twtas, ci_agg, agg.pair, w, beam_numbers, warnings, separation)
