"""Excel output: link-budget import sheet, per-direction plans, C/I matrices, inputs."""
from __future__ import annotations

import numpy as np
from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .ci import CI_CAP_DB
from .planner import DirectionPlan

HDR_FILL = PatternFill("solid", fgColor="002060")
HDR_FONT = Font(bold=True, color="FFFFFF")
RED = PatternFill("solid", fgColor="F8CBAD")
GREEN = PatternFill("solid", fgColor="C6EFCE")
GREY = PatternFill("solid", fgColor="D9D9D9")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _table(ws, headers, rows, start_row=1, widths=None):
    for c, h in enumerate(headers, 1):
        cell = ws.cell(start_row, c, h)
        cell.fill, cell.font, cell.border = HDR_FILL, HDR_FONT, BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r, row in enumerate(rows, start_row + 1):
        for c, v in enumerate(row, 1):
            cell = ws.cell(r, c, v)
            cell.border = BORDER
    for c, h in enumerate(headers, 1):
        w = widths[c - 1] if widths else max(len(str(h)), *(len(str(r[c - 1])) for r in rows)) + 2 if rows else len(h) + 2
        ws.column_dimensions[get_column_letter(c)].width = min(max(w, 8), 40)
    ws.freeze_panes = ws.cell(start_row + 1, 1)


def _ci(v):
    return None if v is None or not np.isfinite(v) or v >= CI_CAP_DB else round(float(v), 2)


def _worst_interferer(plan: DirectionPlan, beam: int):
    i = plan.beam_numbers.index(beam)
    w = plan.weights[i]
    cands = [(plan.pair_ci[i, j] - 10 * np.log10(w[j]), plan.beam_numbers[j])
             for j in range(len(w)) if w[j] > 0]
    if not cands:
        return None, None
    v, b = min(cands)
    if not np.isfinite(v) or v >= CI_CAP_DB:
        return None, None
    return f"B{b}", round(float(v), 2)


def _nearest_cochannel(plan: DirectionPlan, beam: int):
    if plan.separation is None:
        return "-"
    i = plan.beam_numbers.index(beam)
    co = [j for j in range(len(plan.beam_numbers)) if plan.weights[i, j] >= 1.0]
    if not co:
        return "-"
    j = min(co, key=lambda j: plan.separation[i, j])
    return f"B{plan.beam_numbers[j]} ({plan.separation[i, j]:.1f})"


def write_excel(path, plans: dict[str, DirectionPlan], beams_info, inputs: dict,
                threshold_db: float, classification: str | None = None):
    wb = Workbook()

    # 1) Flat sheet for the link budget tool import
    ws = wb.active
    ws.title = "LinkBudget_Import"
    hdr = ["Direction", "Beam", "Beam Name", "Polarization", "TWTA", "TWTA Shared",
           "Slot", "Start Freq (GHz)", "Stop Freq (GHz)", "Center Freq (GHz)",
           "Bandwidth (MHz)", "Aggregate C/I (dB)"]
    rows = []
    for d, plan in plans.items():
        for a in sorted(plan.assignments, key=lambda a: a.beam):
            rows.append([d, a.beam, f"B{a.beam}", a.pol, a.twta, "Yes" if a.shared else "No",
                         a.slot, round(a.f_start_ghz, 4), round(a.f_stop_ghz, 4), round(a.fc_ghz, 4),
                         a.bw_mhz, _ci(plan.ci_agg[a.beam])])
    _table(ws, hdr, rows)

    # 2) Per-direction plan with C/I verdict
    for d, plan in plans.items():
        ws = wb.create_sheet(f"{d}_Plan")
        hdr = ["Beam", "Polarization", "TWTA", "TWTA Shared", "Slot", "Start (GHz)", "Stop (GHz)",
               "Center (GHz)", "BW (MHz)", "Aggregate C/I (dB)", "Worst Interferer",
               "Worst single-entry C/I (dB)", "Nearest co-channel beam (spacing in beam radii)",
               f"Meets {threshold_db} dB"]
        rows = []
        for a in sorted(plan.assignments, key=lambda a: a.beam):
            wi, wv = _worst_interferer(plan, a.beam)
            ci = _ci(plan.ci_agg[a.beam])
            ok = "Yes" if ci is None or ci >= threshold_db else "NO"
            rows.append([f"B{a.beam}", a.pol, a.twta, "Yes" if a.shared else "No", a.slot,
                         round(a.f_start_ghz, 4), round(a.f_stop_ghz, 4), round(a.fc_ghz, 4),
                         a.bw_mhz, ci if ci is not None else "no co-channel overlap", wi or "-",
                         wv if wv is not None else "-", _nearest_cochannel(plan, a.beam), ok])
        _table(ws, hdr, rows)
        last = len(rows) + 1
        ws.conditional_formatting.add(f"N2:N{last}", CellIsRule(operator="equal", formula=['"NO"'], fill=RED))
        ws.conditional_formatting.add(f"N2:N{last}", CellIsRule(operator="equal", formula=['"Yes"'], fill=GREEN))

        r0 = last + 3
        ws.cell(r0, 1, "TWTA channels").font = Font(bold=True)
        _table(ws, ["TWTA", "Polarization", "Start (GHz)", "Stop (GHz)", "Span (MHz)", "Beams"],
               [[t.name, t.pol, round(t.f_start_ghz, 4), round(t.f_stop_ghz, 4),
                 round((t.f_stop_ghz - t.f_start_ghz) * 1000, 1), ", ".join(f"B{b}" for b in t.beams)]
                for t in plan.twtas], start_row=r0 + 1,
               widths=[12, 13, 12, 12, 12, 20, 12, 13, 10, 18, 16, 22, 12])
        ws.freeze_panes = "A2"
        r0 += len(plan.twtas) + 3
        for note in plan.notes:
            ws.cell(r0, 1, note).font = Font(bold=True)
            r0 += 1
        for w in plan.warnings:
            ws.cell(r0, 1, f"WARNING: {w}").font = Font(bold=True, color="C00000")
            r0 += 1
        if plan.suggestions:
            from .planner import suggestions_as_input
            r0 += 1
            ws.cell(r0, 1, f"Bandwidth suggestions (beams below {threshold_db} dB: reductions that clear "
                           f"co-channel overlap)").font = Font(bold=True)
            srows = [[f"B{g['beam']}", round(g["start_ghz"], 4), round(g["stop_ghz"], 4), round(g["bw_mhz"], 3),
                      round(g["new_start_ghz"], 4) if g["new_bw_mhz"] else "-",
                      round(g["new_stop_ghz"], 4) if g["new_bw_mhz"] else "-",
                      g["new_bw_mhz"] if g["new_bw_mhz"] else "-",
                      g["reduction_mhz"] if g["new_bw_mhz"] else "-",
                      _ci(g["ci_db"]) if _ci(g["ci_db"]) is not None else "no overlap",
                      (_ci(g["new_ci_db"]) if _ci(g["new_ci_db"]) is not None else "no overlap")
                      if g["new_ci_db"] is not None else "-",
                      g["reason"] if g["new_bw_mhz"] else g["action"]] for g in plan.suggestions]
            _table(ws, ["Beam", "Start (GHz)", "Stop (GHz)", "BW (MHz)", "Suggested start (GHz)",
                        "Suggested stop (GHz)", "Suggested BW (MHz)", "Reduction (MHz)", "C/I now (dB)",
                        "C/I after (dB)", "Why"], srows, start_row=r0 + 1)
            txt = suggestions_as_input(plan.suggestions)
            if txt:
                ws.cell(r0 + len(srows) + 2, 1, f"As per-beam bandwidth input: {txt}")

    # 3) Pairwise C/I matrices
    for d, plan in plans.items():
        ws = wb.create_sheet(f"{d}_CI_Matrix")
        n = len(plan.beam_numbers)
        ws.cell(1, 1, f"{d} single-entry C/I (dB): row = victim beam, column = interfering beam. "
                      f"Shaded red: co-frequency co-polar in the proposed plan and below "
                      f"{threshold_db} dB; grey: not co-frequency/co-polar in the plan. Blank: the interferer's "
                      f"GXT contours do not reach the victim coverage (no interference in contour data).").font = Font(italic=True)
        hdr = ["Victim \\ Interferer"] + [f"B{b}" for b in plan.beam_numbers]
        rows = []
        for i, b in enumerate(plan.beam_numbers):
            rows.append([f"B{b}"] + [None if i == j else _ci(plan.pair_ci[i, j]) for j in range(n)])
        _table(ws, hdr, rows, start_row=3, widths=[18] + [8] * n)
        for i in range(n):
            for j in range(n):
                cell = ws.cell(4 + i, 2 + j)
                if i == j:
                    cell.fill = PatternFill("solid", fgColor="000000")
                elif plan.weights[i, j] >= 1.0:
                    if plan.pair_ci[i, j] < threshold_db:
                        cell.fill = RED
                else:
                    cell.fill = GREY

    # 4) Beams
    ws = wb.create_sheet("Beams")
    _table(ws, ["Beam", "GXT [Bn] section", "Boresight Lon (deg)", "Boresight Lat (deg)", "Peak level",
                "Contour levels (dB rel.)"],
           [[f"B{b.number}", f"B{b.gxt_id}", b.lon0, b.lat0, b.peak_db,
             ", ".join(f"{c.level_db:g}" for c in b.contours)]
            for b in beams_info])

    # 5) Inputs & assumptions
    ws = wb.create_sheet("Inputs")
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 90
    r = 1
    for k, v in inputs.items():
        ws.cell(r, 1, k).font = Font(bold=True)
        ws.cell(r, 2, str(v)).alignment = Alignment(wrap_text=True)
        r += 1

    if classification:
        for s in wb.worksheets:
            s.oddFooter.center.text = f"Classification: {classification}"
            s.oddHeader.right.text = classification
    wb.save(path)


def add_gateway_sheet(path: str, gp, classification: str | None = None):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ws = wb.create_sheet("GW_Plan", 1)
    band = {"Ka": "Ka FSS", "QV": "Q/V"}.get(gp.cfg.band, gp.cfg.band)
    r = 1
    ws.cell(r, 1, "Gateway frequency plan").font = Font(bold=True, size=13)
    r += 1
    info = [
        ("Gateway band", band),
        ("GW uplink ranges (GHz) - FWD feeder", ", ".join(f"{a:g}-{b:g}" for a, b in gp.cfg.ranges("uplink"))),
        ("GW downlink ranges (GHz) - RTN feeder", ", ".join(f"{a:g}-{b:g}" for a, b in gp.cfg.ranges("downlink"))),
        ("Guard between blocks (MHz)", gp.cfg.guard_mhz),
        ("Active gateways required", gp.n_active),
        ("Polarisation use (chosen)", f"{gp.pol_mode_used}: {' / '.join(gp.pols_used)}"),
        ("Spare gateways (site proposal only)", gp.cfg.n_spare),
    ]
    for d, fp in gp.feeders.items():
        info.append((f"Total {d} user bandwidth carried (MHz)", round(sum(x.block.width_mhz for x in fp.placed), 3)))
    for k, v in info:
        ws.cell(r, 1, k).font = Font(bold=True)
        ws.cell(r, 2, v)
        r += 1
    for w in gp.warnings:
        ws.cell(r, 1, f"WARNING: {w}").font = Font(bold=True, color="C00000")
        r += 1
    if gp.mismatched_beams:
        ws.cell(r, 1, "Note: beams served by different gateways in FWD and RTN: "
                + ", ".join(f"B{b}" for b in gp.mismatched_beams)).font = Font(italic=True)
        r += 1

    r += 1
    ws.cell(r, 1, "Polarisation options compared").font = Font(bold=True)
    _table(ws, ["Option", "Polarisations", "Gateways needed", "GWs for FWD", "GWs for RTN",
                "Smallest spare spectrum per GW/pol (MHz)", "Chosen"],
           [[o["mode"], " / ".join(o["pols"]), o["n_gw"], o["n_fwd"], o["n_rtn"], round(o["margin_mhz"], 1),
             "Yes" if o["mode"] == gp.pol_mode_used else ""] for o in gp.options], start_row=r + 1)
    r += len(gp.options) + 3

    for d, fp in gp.feeders.items():
        ws.cell(r, 1, f"{fp.link} ({d} feeder): TWTA blocks").font = Font(bold=True)
        rows = []
        for x in sorted(fp.placed, key=lambda q: (q.gw, gp.pols_used.index(q.pol), q.f_start_ghz)):
            b = x.block
            rows.append([f"GW{x.gw}", x.pol, b.twta, ", ".join(f"B{k}" for k in b.beams), b.width_mhz,
                         round(x.f_start_ghz, 4), round(x.f_stop_ghz, 4),
                         round(b.user_start_ghz, 4), round(b.user_stop_ghz, 4)])
        _table(ws, ["Gateway", "Polarisation", "TWTA", "Beams", "Block BW (MHz)", "GW start (GHz)",
                    "GW stop (GHz)", "User start (GHz)", "User stop (GHz)"], rows, start_row=r + 1)
        r += len(rows) + 3

    ws.cell(r, 1, "Beam to gateway").font = Font(bold=True)
    beams = sorted(set(gp.beam_gw["FWD"]) | set(gp.beam_gw["RTN"]))
    _table(ws, ["Beam", "FWD gateway", "RTN gateway"],
           [[f"B{b}", f"GW{gp.beam_gw['FWD'][b]}" if b in gp.beam_gw["FWD"] else "-",
             f"GW{gp.beam_gw['RTN'][b]}" if b in gp.beam_gw["RTN"] else "-"] for b in beams], start_row=r + 1)
    r += len(beams) + 3

    if gp.sites:
        ws.cell(r, 1, "Proposed gateway sites (gateway band shares the user-beam band)").font = Font(bold=True)
        _table(ws, ["Site", "Role", "Latitude (deg)", "Longitude (deg)", "Nearest user beam",
                    "Distance to its outermost contour (km)", "On land", "Note"],
               [[s.name, s.role, s.lat, s.lon, f"B{s.nearest_beam}" if s.nearest_beam else "-",
                 s.edge_distance_km, {True: "Yes", False: "No", None: "not checked"}[s.on_land], s.note]
                for s in gp.sites], start_row=r + 1)
        r += len(gp.sites) + 2
        ws.cell(r, 1, f"Sites are outside every user-beam GXT contour, at least {gp.cfg.edge_buffer_km:g} km "
                      f"from a contour edge and {gp.cfg.min_separation_km:g} km from each other (frequency "
                      f"reuse between gateways), closest to the coverage centre. Check terrestrial "
                      f"suitability (fibre, rain zone, permits).").font = Font(italic=True)
    for col, wdt in zip("ABCDEFGHI", [34, 22, 16, 22, 18, 22, 16, 16, 16]):
        ws.column_dimensions[col].width = wdt
    ws.freeze_panes = None
    if classification:
        ws.oddFooter.center.text = f"Classification: {classification}"
        ws.oddHeader.right.text = classification
    wb.save(path)
