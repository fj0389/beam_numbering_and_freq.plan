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
    n_dedicated: int | None = None        # TWTAs carrying one beam (None = tool decides)
    beams_per_shared: int | None = None   # max beams on a shared TWTA (None = tool decides)
    beam_bw_mhz: dict[int, float] = field(default_factory=dict)   # per-beam bandwidth override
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
    notes: list[str] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    spare_twtas: int = 0


def _floor_to(x: float, raster: float) -> float:
    return math.floor(x / raster + 1e-9) * raster if raster > 0 else x


def twta_loads(cfg: DirectionConfig, n_beams: int) -> list[int]:
    """Beams per TWTA, largest first.

    Default: beams spread as evenly as possible over all TWTAs (12 beams / 8 TWTAs ->
    4 x 2 + 4 x 1; 12 beams / 2 TWTAs -> 2 x 6). With n_dedicated and/or beams_per_shared
    the layout follows those counts and only the TWTAs needed are used."""
    if cfg.n_twta < 1:
        raise ValueError(f"{cfg.name}: need at least one TWTA")
    if cfg.n_dedicated is None and not cfg.beams_per_shared:
        t = min(cfg.n_twta, n_beams)
        base, extra = divmod(n_beams, t)
        return sorted([base + 1] * extra + [base] * (t - extra), reverse=True)
    d = int(cfg.n_dedicated or 0)
    if d < 0 or d > n_beams:
        raise ValueError(f"{cfg.name}: {d} dedicated TWTAs requested but there are {n_beams} beams")
    rest = n_beams - d
    shared: list[int] = []
    if rest:
        if cfg.beams_per_shared:
            k = int(cfg.beams_per_shared)
            if k < 2:
                raise ValueError(f"{cfg.name}: beams per shared TWTA must be 2 or more")
        else:
            free = cfg.n_twta - d
            if free < 1:
                raise ValueError(f"{cfg.name}: {d} dedicated TWTAs leave no TWTA for the other "
                                 f"{rest} beams (only {cfg.n_twta} TWTAs)")
            k = max(2, math.ceil(rest / free))
        m = math.ceil(rest / k)
        base, extra = divmod(rest, m)          # spread evenly: 12 beams, max 5 -> 4, 4, 4
        shared = [base + 1] * extra + [base] * (m - extra)
    loads = sorted(shared + [1] * d, reverse=True)
    if len(loads) > cfg.n_twta:
        raise ValueError(f"{cfg.name}: this layout needs {len(loads)} TWTAs ({d} dedicated + "
                         f"{len(shared)} shared with up to {max(shared, default=0)} beams) but the "
                         f"payload has {cfg.n_twta}; add TWTAs, or allow more beams per shared TWTA")
    return loads


def build_positions(cfg: DirectionConfig, n_beams: int, pol_counts: dict[str, int] | None = None):
    segs = cfg.allowed_segments()
    if any(b <= a for a, b in segs):
        raise ValueError(f"{cfg.name}: each frequency range must have stop above start")
    for (a0, b0), (a1, b1) in zip(segs, segs[1:]):
        if a1 < b0:
            raise ValueError(f"{cfg.name}: frequency ranges {a0}-{b0} and {a1}-{b1} GHz overlap")
    # A TWTA channel must sit inside one contiguous allowed range.
    band_mhz = max(b - a for a, b in segs) * 1000
    loads = twta_loads(cfg, n_beams)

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
            if len(bws) == 1:                    # one value: every shared beam gets it
                bws = bws * k
            if len(bws) != k:
                raise ValueError(f"{cfg.name}: user shared bandwidths give {len(bws)} values but "
                                 f"{k} beams share this TWTA; give one value for all beams, or "
                                 f"{k} values")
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


def segment_candidates(cfg):
    """Where a TWTA channel may sit: (range start, range stop, edge) with edge 0 = aligned to
    the low end of an allowed range, 1 = aligned to its high end."""
    mode = cfg.twta_alignment
    out = []
    for a, b in cfg.allowed_segments():
        if mode in ("auto", "low"):
            out.append((a, b, 0))
        if mode in ("auto", "high"):
            out.append((a, b, 1))
    return out


class _Layout:
    """Beam frequencies for an assignment (beam at each position) and TWTA alignment.
    A beam's bandwidth is its per-beam value if given, else the position's default, so the
    width of a shared TWTA channel depends on which beams it carries."""

    def __init__(self, cfg, positions, n_twta, beam_bw):
        self.cfg = cfg
        self.positions = positions
        self.cands = segment_candidates(cfg)
        self.twta_pos = [sorted((pi for pi, p in enumerate(positions) if p.twta == t),
                                key=lambda pi: positions[pi].slot) for t in range(n_twta)]
        self.pos_bw = np.array([p.bw_mhz for p in positions])
        self.beam_bw = beam_bw
        self.limit = [min(cfg.twta_max_bw_mhz, (b - a) * 1000) for a, b, _ in self.cands]

    def bandwidths(self, perm):
        bw = self.pos_bw.copy()
        own = self.beam_bw[perm]
        has = ~np.isnan(own)
        bw[has] = own[has]
        return bw

    def spans(self, perm):
        bw = self.bandwidths(perm)
        sp = self.cfg.shared_spacing_mhz
        return [bw[pis].sum() + sp * (len(pis) - 1) for pis in self.twta_pos], bw

    def freqs(self, perm, align):
        """lo, hi (GHz) per position and the total MHz by which TWTA channels overflow."""
        n = len(self.positions)
        lo, hi = np.empty(n), np.empty(n)
        bw = self.bandwidths(perm)
        sp = self.cfg.shared_spacing_mhz
        excess = 0.0
        for t, pis in enumerate(self.twta_pos):
            span = bw[pis].sum() + sp * (len(pis) - 1)
            a, b, edge = self.cands[align[t]]
            excess += max(0.0, span - self.limit[align[t]])
            start = a if edge == 0 else b - span / 1000
            off = 0.0
            for pi in pis:
                lo[pi] = start + off / 1000
                hi[pi] = lo[pi] + bw[pi] / 1000
                off += bw[pi] + sp
        return lo, hi, excess


def optimise(cfg: DirectionConfig, beam_numbers: list[int], agg: AggregateCI, xpd_db: float | None,
             iterations: int, restarts: int, seed: int, agg_full: AggregateCI | None = None,
             separation: np.ndarray | None = None, ci_threshold: float = 20.0) -> DirectionPlan:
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
    num_to_idx = {b: i for i, b in enumerate(beam_numbers)}
    beam_bw = np.full(n, np.nan)
    band_mhz = max(b - a for a, b in cfg.allowed_segments()) * 1000
    for b, v in (cfg.beam_bw_mhz or {}).items():
        if int(b) not in num_to_idx:
            raise ValueError(f"{cfg.name}: per-beam bandwidth given for B{b}, which is not in the GXT file")
        v = float(v)
        if v <= 0 or v > min(cfg.twta_max_bw_mhz, band_mhz) + 1e-9:
            raise ValueError(f"{cfg.name}: B{b} bandwidth {v:g} MHz must be above 0 and at most "
                             f"{min(cfg.twta_max_bw_mhz, band_mhz):g} MHz (TWTA maximum / widest range)")
        beam_bw[num_to_idx[int(b)]] = _floor_to(v, cfg.bw_round_mhz)
    lay = _Layout(cfg, positions, n_twta, beam_bw)
    n_cand_all = len(lay.cands)
    # Alignment choices that fit each TWTA's default channel width (used to start the search).
    fit0 = [[c for c in range(n_cand_all) if spans[t] <= lay.limit[c] + 1e-6] for t in range(n_twta)]
    for t, f in enumerate(fit0):
        if not f and not cfg.beam_bw_mhz:
            raise ValueError(f"{cfg.name}: a {spans[t]:g} MHz TWTA channel does not fit in any allowed "
                             f"frequency range; widen a range or reduce TWTA/beam bandwidth")
    n_cand = np.full(n_twta, n_cand_all)

    # allowed[b, pos]: beam b may sit at position pos
    allowed = np.ones((n, n), dtype=bool)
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
        lo, hi, excess = lay.freqs(perm, align)
        # perm[pos] = beam index at that position -> per-beam arrays
        pol = np.empty(n, dtype=object)
        blo, bhi = np.empty(n), np.empty(n)
        for pi, bi in enumerate(perm):
            pol[bi], blo[bi], bhi[bi] = positions[pi].pol, lo[pi], hi[pi]
        w = weights(pol, blo, bhi, xpd_db)
        ci = agg.per_beam(w)
        s = ci.min() + 0.02 * ci.mean() - 0.0001 * np.sort(ci)[:2].sum()
        if excess > 0:                 # a TWTA channel is wider than allowed: infeasible
            s -= 1e4 + 10 * excess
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
        return np.array([f[rng.integers(len(f))] if f else rng.integers(n_cand_all) for f in fit0])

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
    lo, hi, excess = lay.freqs(perm, align)
    if excess > 1e-6:
        sp_now, _ = lay.spans(perm)
        worst = max(range(n_twta), key=lambda t: sp_now[t] - lay.limit[align[t]])
        raise ValueError(f"{cfg.name}: the beam bandwidths do not fit: a TWTA would need "
                         f"{sp_now[worst]:g} MHz but at most {lay.limit[align[worst]]:g} MHz is available "
                         f"(TWTA maximum or allowed range). Reduce per-beam / shared bandwidths or spacing")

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
    plan = DirectionPlan(cfg, assigns, twtas, ci_agg, agg.pair, w, beam_numbers, warnings, separation)
    loads = [len(t.beams) for t in twtas]
    plan.spare_twtas = cfg.n_twta - n_twta
    plan.notes.append(f"{n_twta} of {cfg.n_twta} TWTAs used ("
                      f"{sum(1 for k in loads if k == 1)} dedicated, "
                      f"{sum(1 for k in loads if k > 1)} shared"
                      + (f" with {'/'.join(map(str, sorted({k for k in loads if k > 1}, reverse=True)))} beams"
                         if any(k > 1 for k in loads) else "") + ")"
                      + (f"; {plan.spare_twtas} spare" if plan.spare_twtas else ""))
    plan.suggestions = suggest_bandwidth(plan, agg_full or agg, xpd_db, ci_threshold)
    return plan


def _subtract(iv: tuple[float, float], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [iv]
    for c0, c1 in cuts:
        nxt = []
        for a, b in pieces:
            if c1 <= a or c0 >= b:
                nxt.append((a, b))
                continue
            if c0 > a:
                nxt.append((a, c0))
            if c1 < b:
                nxt.append((c1, b))
        pieces = nxt
    return pieces


def suggest_bandwidth(plan: DirectionPlan, agg: AggregateCI, xpd_db: float | None,
                      threshold: float, margin_db: float = 3.0, min_keep: float = 0.1) -> list[dict]:
    """Bandwidth reductions that remove harmful co-frequency overlap, for beams below the C/I
    threshold (harmful = co-polar beam with single-interferer C/I < threshold + margin).

    Per victim, worst first:
      * reduce the victim alone, keeping the largest part of its channel no harmful beam
        uses, when that costs it at most half its bandwidth;
      * otherwise split each overlap between the victim and the other beam (both give up
        part of their channel, e.g. two beams on the same 200 MHz -> 100 MHz each).
    Each change is taken into account for the following beams; C/I after is re-computed."""
    idx = {b: i for i, b in enumerate(plan.beam_numbers)}
    num = plan.beam_numbers
    n = len(idx)
    pol = np.empty(n, dtype=object)
    lo, hi = np.empty(n), np.empty(n)
    for a in plan.assignments:
        i = idx[a.beam]
        pol[i], lo[i], hi[i] = a.pol, a.f_start_ghz, a.f_stop_ghz
    lo0, hi0 = lo.copy(), hi.copy()
    w = weights(pol, lo, hi, xpd_db)
    ci = agg.per_beam(w)
    ci0 = ci.copy()
    changed: dict[int, str] = {}           # beam index -> reason
    unsolved = []
    for i in np.argsort(ci):
        if ci[i] >= threshold:
            continue
        harm = [j for j in range(n) if w[i, j] >= 1.0 and agg.pair[i, j] < threshold + margin_db]
        if not harm:
            continue
        names = ", ".join(f"B{num[j]}" for j in harm)
        bw_i = hi[i] - lo[i]
        # Option 1: the victim alone gives up the overlap.
        pieces = [q for q in _subtract((lo[i], hi[i]), [(max(lo[i], lo[j]), min(hi[i], hi[j])) for j in harm])
                  if q[1] - q[0] > 1e-9]
        best = max(pieces, key=lambda q: q[1] - q[0]) if pieces else None
        lo2, hi2 = lo.copy(), hi.copy()
        if best and best[1] - best[0] >= 0.5 * bw_i - 1e-9:
            lo2[i], hi2[i] = best
            changed[i] = f"clears overlap with {names}"
        else:
            # Option 2: split each overlap between the two beams.
            ok = True
            for j in harm:
                c0, c1 = max(lo2[i], lo2[j]), min(hi2[i], hi2[j])
                if c1 <= c0:
                    continue
                m = (c0 + c1) / 2
                if lo2[i] <= lo2[j] and hi2[i] <= hi2[j]:      # victim on the low side
                    hi2[i], lo2[j] = m, m
                elif lo2[i] >= lo2[j] and hi2[i] >= hi2[j]:    # victim on the high side
                    lo2[i], hi2[j] = m, m
                else:                                          # one channel inside the other
                    ok = False
                    break
                changed[j] = f"shares its channel with B{num[i]}"
            if not ok or min(hi2[k] - lo2[k] for k in [i] + harm) < min_keep * min(hi0[k] - lo0[k] for k in [i] + harm):
                unsolved.append((i, names))
                for j in harm:
                    changed.pop(j, None) if lo2[j] == lo[j] and hi2[j] == hi[j] else None
                continue
            changed[i] = f"shares its channel with {names}"
        lo, hi = lo2, hi2
        w = weights(pol, lo, hi, xpd_db)
        ci = agg.per_beam(w)
    out = []
    for i in sorted(changed, key=lambda k: num[k]):
        if abs(lo[i] - lo0[i]) < 1e-9 and abs(hi[i] - hi0[i]) < 1e-9:
            continue
        bw0, bw1 = (hi0[i] - lo0[i]) * 1000, (hi[i] - lo[i]) * 1000
        out.append({"beam": num[i], "start_ghz": lo0[i], "stop_ghz": hi0[i], "bw_mhz": bw0,
                    "new_start_ghz": lo[i], "new_stop_ghz": hi[i], "new_bw_mhz": round(bw1, 3),
                    "reduction_mhz": round(bw0 - bw1, 3), "ci_db": float(ci0[i]), "new_ci_db": float(ci[i]),
                    "reason": changed[i],
                    "action": f"reduce {bw0:g} -> {bw1:g} MHz ({lo[i]:.4f}-{hi[i]:.4f} GHz), {changed[i]}"})
    for i, names in unsolved:
        out.append({"beam": num[i], "start_ghz": lo0[i], "stop_ghz": hi0[i], "bw_mhz": (hi0[i] - lo0[i]) * 1000,
                    "new_start_ghz": None, "new_stop_ghz": None, "new_bw_mhz": None, "reduction_mhz": None,
                    "ci_db": float(ci0[i]), "new_ci_db": None, "reason": f"overlap with {names}",
                    "action": f"no useful reduction (overlap with {names}): move the beam to other "
                              f"frequencies or polarisation"})
    return out


def suggestions_as_input(sugg: list[dict]) -> str:
    """Per-beam bandwidth text for the suggestions, e.g. '5=300, 9=250'."""
    return ", ".join(f"{s['beam']}={s['new_bw_mhz']:g}" for s in sugg if s.get("new_bw_mhz"))
