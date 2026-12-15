"""C/I engine: coverage areas, pairwise and aggregate C/I between beams.

Forward (satellite -> user, downlink):
    user at p in the coverage of beam i receives wanted beam i and unwanted beam j
    C/I_ij(p) = G_i(p) - G_j(p)          (equal EIRP density per beam assumed)
    aggregate: C/I_i(p) = G_i(p) - 10log10( sum_j w_ij 10^(G_j(p)/10) ), worst p.

Return (user -> satellite, uplink), power-controlled terminals so every carrier
arrives at the same level in its own beam:
    interfering terminal at q in coverage of beam j leaks into beam i
    C/I_ij = min over q in cov_j of ( G_j(q) - G_i(q) )
    aggregate: power sum of the worst-case single-interferer terms.

w_ij = 1 for co-frequency co-polar beams, 10^(-XPD/10) for co-frequency
cross-polar beams (or 0 when cross-pol is ignored), 0 for beams that do not overlap in frequency.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .gxt import GxtFile
from .pattern import BeamModel, to_sat_angles

CI_CAP_DB = 99.0


@dataclass
class CoverageGrid:
    lon: np.ndarray            # (P,)
    lat: np.ndarray
    gain: np.ndarray           # (N, P) absolute gain of every beam at every grid point
    rel: np.ndarray            # (N, P) gain relative to each beam's peak
    cov: np.ndarray            # (N, P) bool, point belongs to beam i's coverage
    models: list[BeamModel]


def build_grid(gxt: GxtFile, sat_lon: float, coverage_level_db: float, best_server: bool,
               step_deg: float, sidelobe_floor_db: float | None) -> CoverageGrid:
    models = [BeamModel(b, sat_lon, sidelobe_floor_db) for b in gxt.beams]
    lons = np.concatenate([c.lon for b in gxt.beams for c in b.contours])
    lats = np.concatenate([c.lat for b in gxt.beams for c in b.contours])
    pad = 1.0
    lo = np.arange(lons.min() - pad, lons.max() + pad + step_deg, step_deg)
    la = np.arange(lats.min() - pad, lats.max() + pad + step_deg, step_deg)
    LON, LAT = np.meshgrid(lo, la)
    lon, lat = LON.ravel(), LAT.ravel()
    u, v = to_sat_angles(lon, lat, sat_lon)
    rel = np.array([m.rel_gain(u, v) for m in models])
    gain = rel + np.array([m.peak for m in models])[:, None]
    cov = rel >= coverage_level_db
    if best_server:
        best = gain.argmax(0)
        cov &= best[None, :] == np.arange(len(models))[:, None]
    for i, m in enumerate(models):
        if not cov[i].any():
            raise ValueError(f"Beam {m.beam.name} has no coverage points; use a finer grid "
                             f"step or a lower coverage level")
    return CoverageGrid(lon, lat, gain, rel, cov, models)


def pairwise_ci(grid: CoverageGrid, direction: str) -> tuple[np.ndarray, list[np.ndarray]]:
    """Single-interferer worst-case C/I matrix CI[i, j] (interference from j into victim i).

    Also returns, per victim, the indices of its 'critical' grid points: the points where
    each interferer hurts most. They let the optimiser evaluate aggregate forward C/I fast.
    """
    n = grid.gain.shape[0]
    ci = np.full((n, n), np.inf)
    critical: list[np.ndarray] = []
    for i in range(n):
        pts = np.flatnonzero(grid.cov[i])
        crit = set()
        for j in range(n):
            if i == j:
                continue
            if direction == "FWD":
                d = grid.gain[i, pts] - grid.gain[j, pts]
                ci[i, j] = d.min()
                k = min(25, len(pts))
                crit.update(pts[np.argpartition(d, k - 1)[:k]].tolist())
            else:
                q = np.flatnonzero(grid.cov[j])
                ci[i, j] = (grid.gain[j, q] - grid.gain[i, q]).min()
        critical.append(np.array(sorted(crit), dtype=int) if crit else pts)
    return ci, critical


def weights(pol: np.ndarray, f_lo: np.ndarray, f_hi: np.ndarray, xpd_db: float | None) -> np.ndarray:
    """Interference weight matrix from polarisation and frequency of each beam.

    xpd_db=None ignores cross-polar interference entirely (only co-frequency co-polar counts).
    """
    overlap = (f_lo[:, None] < f_hi[None, :] - 1e-9) & (f_lo[None, :] < f_hi[:, None] - 1e-9)
    same = pol[:, None] == pol[None, :]
    xp = 0.0 if xpd_db is None else 10 ** (-xpd_db / 10)
    w = np.where(overlap, np.where(same, 1.0, xp), 0.0)
    np.fill_diagonal(w, 0.0)
    return w


class AggregateCI:
    """Aggregate C/I per victim beam for a given weight matrix."""

    def __init__(self, grid: CoverageGrid, direction: str, pair_ci: np.ndarray,
                 critical: list[np.ndarray] | None = None):
        self.direction = direction
        self.pair = pair_ci
        n = grid.gain.shape[0]
        if direction == "FWD":
            idx = [critical[i] if critical is not None else np.flatnonzero(grid.cov[i]) for i in range(n)]
            self.vid = np.concatenate([np.full(len(p), i) for i, p in enumerate(idx)])
            pts = np.concatenate(idx)
            self.lin = 10 ** (grid.gain[:, pts] / 10)          # (N, K)
            self.c_db = grid.gain[self.vid, pts]               # wanted level at each point
            self.n = n

    def per_beam(self, w: np.ndarray) -> np.ndarray:
        if self.direction == "FWD":
            interf = (w[self.vid] * self.lin.T).sum(1)        # (K,)
            with np.errstate(divide="ignore"):
                ci = self.c_db - 10 * np.log10(interf)
            out = np.full(self.n, np.inf)
            np.minimum.at(out, self.vid, ci)
        else:
            with np.errstate(over="ignore"):
                s = (w * 10 ** (-np.minimum(self.pair, 300) / 10)).sum(1)
            with np.errstate(divide="ignore"):
                out = -10 * np.log10(s)
        return np.minimum(out, CI_CAP_DB)


def separation_matrix(grid: CoverageGrid) -> np.ndarray:
    """Boresight spacing between beams, in units of the mean outermost-contour radius."""
    m = grid.models
    u = np.array([b.u0 for b in m])
    v = np.array([b.v0 for b in m])
    radius = np.mean([np.sqrt(b.r2[-1]).mean() for b in m])
    d = np.hypot(u[:, None] - u[None, :], v[:, None] - v[None, :]) / radius
    np.fill_diagonal(d, np.inf)
    return d
