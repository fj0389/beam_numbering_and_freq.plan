"""Command-line entry point: python -m beamplan config.yaml"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time

import yaml

from .ci import AggregateCI, build_grid, pairwise_ci, separation_matrix
from .excel_out import add_gateway_sheet, write_excel
from .gateway import GwConfig, plan_feeders, propose_sites
from .contour_image import number_image
from .gxt import parse_gxt
from .layout import build_image_page, build_gw_page, build_page
from .lb_export import fill_template
from .planner import DirectionConfig, optimise
from .preview_out import write_preview
from .visio_out import write_vsdx

OPPOSITE = {"RHCP": "LHCP", "LHCP": "RHCP", "V": "H", "H": "V"}


def parse_ranges(v) -> list[tuple[float, float]]:
    """[a, b] | [[a, b], [c, d]] | "a-b, c-d" (GHz) -> sorted list of (lo, hi)."""
    if isinstance(v, str):
        out = []
        for part in v.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)", part)
            if not m:
                raise ValueError(f"cannot read frequency range '{part}'; write e.g. 19.2-20.2")
            out.append((float(m.group(1)), float(m.group(2))))
    elif v and isinstance(v[0], (list, tuple)):
        out = [(float(a), float(b)) for a, b in v]
    else:
        out = [(float(v[0]), float(v[1]))]
    if not out:
        raise ValueError("no frequency range given")
    return sorted(out)


def _gw_cfg(g: dict) -> GwConfig:
    band = str(g.get("band", "Ka")).replace("/", "").upper().replace("KA", "Ka")
    if band not in ("Ka", "QV"):
        raise ValueError("gateway.band must be Ka or QV")
    pm = g.get("pol_mode", "auto")
    if pm not in ("auto", "dual", "single"):
        raise ValueError("gateway.pol_mode must be auto, dual or single")
    sites = g.get("candidate_sites") or None
    return GwConfig(
        band=band,
        uplink=parse_ranges(g["uplink_ghz"]) if g.get("uplink_ghz") else None,
        downlink=parse_ranges(g["downlink_ghz"]) if g.get("downlink_ghz") else None,
        pol_mode=pm, polarizations=tuple(g.get("polarizations", ["RHCP", "LHCP"])),
        guard_mhz=float(g.get("guard_mhz", 0) or 0), n_spare=int(g.get("n_spare", 1)),
        min_separation_km=float(g.get("min_separation_km", 500)),
        edge_buffer_km=float(g.get("edge_buffer_km", 100)),
        search_margin_deg=float(g.get("search_margin_deg", 6)), candidate_sites=sites)


def _dir_cfg(name: str, d: dict) -> DirectionConfig:
    segs = parse_ranges(d["band_ghz"])
    band = (segs[0][0], max(b for _, b in segs))
    pols = tuple(d.get("polarizations", ["RHCP", "LHCP"]))
    if len(pols) != 2:
        raise ValueError(f"{name}: give exactly two polarisations, e.g. [RHCP, LHCP] or [V, H]")
    return DirectionConfig(
        name=name, band_start_ghz=float(band[0]), band_stop_ghz=float(band[1]),
        n_twta=int(d["n_twta"]), twta_max_bw_mhz=float(d["twta_max_bw_mhz"]),
        shared_spacing_mhz=float(d.get("shared_spacing_mhz", 0)), polarizations=pols,
        twta_alignment=d.get("twta_alignment", "auto"),
        dedicated_bw_mhz=d.get("dedicated_bw_mhz"), bw_round_mhz=float(d.get("bw_round_mhz", 0) or 0),
        dedicated_beams=[int(b) for b in d.get("dedicated_beams", []) or []],
        shared_beams=[int(b) for b in d.get("shared_beams", []) or []],
        shared_bw_mode=d.get("shared_bw_mode", "equal"),
        shared_bw_mhz=d.get("shared_bw_mhz"),
        n_dedicated=None if d.get("dedicated_twtas") in (None, "") else int(d["dedicated_twtas"]),
        beams_per_shared=None if d.get("beams_per_shared_twta") in (None, "") else int(d["beams_per_shared_twta"]),
        beam_bw_mhz=parse_beam_bw(d.get("beam_bw_mhz")),
        segments=segs)


def parse_beam_bw(v) -> dict[int, float]:
    """Per-beam bandwidths: {3: 300, 7: 200} or the text '3=300, B7=200' / '3:300; 7:200'."""
    if not v:
        return {}
    if isinstance(v, dict):
        return {int(str(k).upper().lstrip("B")): float(x) for k, x in v.items()}
    out = {}
    for part in re.split(r"[;,\n]+", str(v)):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"[Bb]?\s*(\d+)\s*[=:]\s*(\d+(?:\.\d+)?)", part)
        if not m:
            raise ValueError(f"cannot read per-beam bandwidth '{part}'; write e.g. 3=300, 7=200")
        out[int(m.group(1))] = float(m.group(2))
    return out


def run(config_path: str, out_dir: str | None = None, quiet: bool = False) -> dict:
    with open(config_path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    base = os.path.dirname(os.path.abspath(config_path))
    return run_config(cfg, base, out_dir, quiet)


def run_config(cfg: dict, base: str, out_dir: str | None = None, quiet: bool = False,
               log=None) -> dict:
    """Run the whole analysis from a config dict; relative paths are resolved against base."""
    if log is None:
        log = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))
    rel = lambda p: p if os.path.isabs(p) else os.path.join(base, p)  # noqa: E731

    an = cfg.get("analysis", {})
    opt = cfg.get("optimiser", {})
    out = cfg.get("output", {})
    cov_level = float(an.get("coverage_level_db", -5))
    mode = an.get("coverage_mode", "contour")
    if mode not in ("contour", "overlap"):
        raise ValueError("analysis.coverage_mode must be 'contour' or 'overlap'")
    best_server = mode == "overlap"
    step = float(an.get("grid_step_deg", 0.05))
    floor = an.get("sidelobe_floor_db")
    floor = None if floor in (None, "", "none", "None") else float(floor)
    xpd = float(an["xpd_db"]) if an.get("consider_cross_pol", False) else None
    thr = float(an.get("ci_threshold_db", 20))
    numbering = cfg.get("beam_numbering", "contour_order")
    iters, restarts, seed = int(opt.get("iterations", 4000)), int(opt.get("restarts", 6)), int(opt.get("seed", 1))

    gxt_cfg = cfg["gxt"] if isinstance(cfg["gxt"], dict) else {"fwd": cfg["gxt"], "rtn": cfg["gxt"]}
    directions = [d for d in ("fwd", "rtn") if d in cfg]
    plans, files, beams_info, peaks, beams_by_dir, sat_lons = {}, {}, None, {}, {}, {}
    for d in directions:
        path = rel(gxt_cfg.get(d) or gxt_cfg.get("fwd") or gxt_cfg.get("rtn"))
        files[d] = path
        gxt = parse_gxt(path, numbering, cfg.get("beam_order"))
        if beams_info is None or d == "fwd":
            beams_info = gxt.beams
        sat_lon = cfg.get("satellite_longitude") or gxt.sat_longitude
        if sat_lon is None:
            raise ValueError("satellite_longitude missing in config and GXT header")
        sat_lons[d.upper()] = float(sat_lon)
        D = d.upper()
        log(f"[{D}] {os.path.basename(path)}: {len(gxt.beams)} beams, satellite {sat_lon} E")
        t0 = time.time()
        grid = build_grid(gxt, float(sat_lon), cov_level, best_server, step, floor)
        pair, critical = pairwise_ci(grid, D)
        agg_fast = AggregateCI(grid, D, pair, critical)
        agg_full = AggregateCI(grid, D, pair) if D == "FWD" else None
        dcfg = _dir_cfg(D, cfg[d])
        if D == "RTN" and "FWD" in plans:
            mode = cfg[d].get("pol_mode", "opposite_of_fwd")
            fwd_pol = {a.beam: a.pol for a in plans["FWD"].assignments}
            if mode == "opposite_of_fwd":
                dcfg.fixed_pol = {b: OPPOSITE.get(p, p) for b, p in fwd_pol.items()}
            elif mode == "same_as_fwd":
                dcfg.fixed_pol = dict(fwd_pol)
            if dcfg.fixed_pol and not set(dcfg.fixed_pol.values()) <= set(dcfg.polarizations):
                raise ValueError("RTN polarisations must be the FWD pair for pol_mode "
                                 f"'{mode}' (got {dcfg.polarizations})")
        numbers = [b.number for b in gxt.beams]
        beams_by_dir[D] = gxt.beams
        peaks[D] = {b.number: b.peak_db for b in gxt.beams}
        plan = optimise(dcfg, numbers, agg_fast, xpd, iters, restarts, seed, agg_full,
                        separation_matrix(grid), thr)
        plans[D] = plan
        worst = min(plan.ci_agg.values())
        wtxt = (f"{worst:.2f} dB" if worst < 99 else "no co-channel overlap within the GXT contours")
        log(f"[{D}] optimised in {time.time() - t0:.1f}s: worst aggregate C/I {wtxt}"
            f" ({sum(v < thr for v in plan.ci_agg.values())} beams below {thr} dB)")
        for note in plan.notes:
            log(f"[{D}] {note}")
        for w in plan.warnings:
            log(f"[{D}] WARNING: {w}")
        for sg in plan.suggestions:
            log(f"[{D}] suggestion B{sg['beam']}: {sg['action']} (C/I {sg['ci_db']:.1f} dB"
                + (f" -> {sg['new_ci_db']:.1f} dB" if sg["new_ci_db"] is not None else "") + ")")

    out_dir = out_dir or rel(out.get("dir", "output"))
    os.makedirs(out_dir, exist_ok=True)
    stem = out.get("basename") or os.path.splitext(os.path.basename(files[directions[0]]))[0]
    title = cfg.get("project", stem)
    classification = out.get("classification")
    gateways = {d.upper(): cfg[d].get("gateways", []) or [] for d in directions}

    gp = None
    gw = cfg.get("gateway") or {}
    if gw.get("enabled"):
        gcfg = _gw_cfg(gw)
        gp = plan_feeders(gcfg, plans.get("FWD"), plans.get("RTN"))
        if gp.shares_user_band:
            gp.sites = propose_sites(gp, beams_by_dir)
        log(f"[GW] {gp.n_active} active gateway(s), {gp.pol_mode_used} polarisation "
            f"({' / '.join(gp.pols_used)}); options: "
            + ", ".join(f"{o['mode']} = {o['n_gw']} GW" for o in gp.options))
        for s in gp.sites:
            log(f"[GW] site {s.name} ({s.role}): {s.lat:.2f} N, {s.lon:.2f} E, "
                f"{s.edge_distance_km:.0f} km from nearest user-beam contour")
        for w in gp.warnings:
            log(f"[GW] WARNING: {w}")
        # Ka: show the gateway occupancy on the user charts, as in the reference drawing.
        if gp.shares_user_band:
            for chart, feeder in (("FWD", "RTN"), ("RTN", "FWD")):
                if chart in plans and feeder in gp.feeders and not gateways.get(chart):
                    rows = []
                    for g in range(1, gp.n_active + 1):
                        for p in gp.pols_used:
                            xs = [x for x in gp.feeders[feeder].placed if x.gw == g and x.pol == p]
                            if xs:
                                rows.append({"name": f"GW{g}", "pol": p,
                                             "start_ghz": min(x.f_start_ghz for x in xs),
                                             "stop_ghz": max(x.f_stop_ghz for x in xs)})
                    gateways[chart] = rows

    page = build_page(plans, beams_info, gateways, cov_level, float(out.get("tick_ghz", 0.5)),
                      title + (f"   [{classification}]" if classification else ""))
    paths = {
        "xlsx": os.path.join(out_dir, f"{stem}_frequency_plan.xlsx"),
        "vsdx": os.path.join(out_dir, f"{stem}_frequency_plan.vsdx"),
        "png": os.path.join(out_dir, f"{stem}_frequency_plan.png"),
    }
    inputs = {
        "Project": title,
        **{f"GXT file ({d.upper()})": os.path.basename(p) for d, p in files.items()},
        "Coverage definition": (f"inside the {cov_level} dB contour" if not best_server else
                                f"overlap-based: points inside the {cov_level} dB contour where the beam "
                                f"is the strongest (boundary = beam cross-over)"),
        "Beam numbering": numbering,
        "Grid step (deg)": step, "Gain outside the outermost contour": "ignored (contour values only)" if floor is None else f"extrapolated, floor {floor} dB rel. peak",
        "Cross-pol interference": "ignored" if xpd is None else f"included, XPD {xpd} dB", "C/I threshold (dB)": thr,
        **{f"{d.upper()} parameters": {k: v for k, v in cfg[d].items() if k != "gateways"} for d in directions},
        "FWD C/I method": "Per point in victim coverage: G_victim - power sum of co-frequency interferers "
                          "(cross-pol reduced by XPD); worst point reported.",
        "RTN C/I method": "Power-controlled terminals: interference from beam j into beam i = worst over "
                          "beam j coverage of G_j - G_i; aggregate = power sum over co-frequency interferers.",
        "Gain model": "GXT contour values, interpolated between contours in satellite angle space "
                      "(linear in r^2). " + ("A beam contributes no interference outside its outermost "
                      "contour; C/I shown as blank / 'no co-channel overlap' means no co-channel beam's "
                      "contours reach the victim coverage." if floor is None else
                      "Parabolic extrapolation beyond the outermost contour down to the floor."),
    }
    if classification:
        inputs["Classification"] = classification
    write_excel(paths["xlsx"], plans, beams_info, inputs, thr, classification)
    pages = [("Frequency Plan", page)]
    if gp:
        gw_page = build_gw_page(gp, beams_by_dir.get("FWD") or beams_info, float(out.get("tick_ghz", 0.5)), title)
        pages.append(("Gateway Plan", gw_page))
        add_gateway_sheet(paths["xlsx"], gp, classification)
        paths["gw_png"] = os.path.join(out_dir, f"{stem}_gateway_plan.png")
        write_preview(paths["gw_png"], gw_page)
    ci = cfg.get("contour_image") or {}
    img_res = None
    if ci.get("path"):
        sat = cfg.get("satellite_longitude") or sat_lons.get("FWD") or next(iter(sat_lons.values()))
        img_beams = beams_by_dir.get(ci.get("direction", "FWD").upper()) or beams_info
        img_res = number_image(rel(ci["path"]), img_beams, float(sat), out_dir, stem, ci, log)
        paths.update({f"img_{k}": v for k, v in img_res["paths"].items()})
        fit = img_res["fit"]
        note = (f"Beam numbers ({numbering}) on the supplied contour plot; {fit.method} alignment, "
                f"projection {fit.projection}"
                + (f", {fit.match_fraction:.0%} of GXT contour points matched" if fit.method == "auto" else ""))
        pages.append(("Numbered Contours",
                      build_image_page(img_res["paths"].get("numbered_png", img_res["paths"]["numbered"]),
                                       title + " - numbered beam contours", note)))
    write_vsdx(paths["vsdx"], pages, title=title)
    write_preview(paths["png"], page)
    lb = cfg.get("link_budget") or {}
    for d, tpl in (lb.get("templates") or {}).items():
        D = d.upper()
        if D not in plans or not tpl:
            continue
        p = os.path.join(out_dir, f"{stem}_{D}_link_budget_import.xlsx")
        fill_template(rel(tpl), p, plans[D], peaks[D], lb)
        paths[f"lb_{D}"] = p
    for k, p in paths.items():
        log(f"wrote {p}")
    return {"plans": plans, "paths": paths, "gateway": gp, "image": img_res}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Multibeam C/I analysis and frequency plan generator")
    ap.add_argument("config", help="YAML configuration file")
    ap.add_argument("-o", "--out", help="output directory (overrides config)")
    a = ap.parse_args(argv)
    try:
        run(a.config, a.out)
    except (ValueError, FileNotFoundError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
