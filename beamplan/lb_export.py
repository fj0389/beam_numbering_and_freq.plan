"""Fill a link-budget import template (e.g. fwd_user_beams_template_2.xlsx) with the plan.

The template is copied, so its titles and formatting are kept. Columns are recognised by
their header text, so the column order may change. The header row is the first row that
contains a "Beam" cell; data is written from the row below it.

Recognised headers (case-insensitive):
  Beam                          -> beam label, e.g. "B1"   (link_budget.beam_label)
  TWT / TWTA                    -> TWTA label, e.g. "TWT1" (link_budget.twt_label)
  Peak Directivity / Peak Gain  -> peak level of the beam from the GXT file of that direction
  TWT BW                        -> occupied TWTA bandwidth (beams + guard), MHz
  Beam BW                       -> beam bandwidth, MHz
  ... Freq ...                  -> beam centre frequency, MHz
  Polarization                  -> polarisation
Any other header (e.g. "LB [dB]", "CF [dB]", "Peak EIRP [dBW]", "Status") is filled from
link_budget.values in the config: a constant, or a {beam number: value} map. Unlisted
columns are left empty.
"""
from __future__ import annotations

import re
import shutil

from openpyxl import load_workbook

from .planner import DirectionPlan


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _role(header: str) -> str | None:
    h = _norm(header)
    if h == "beam" or h.startswith("beam id") or h.startswith("beam name"):
        return "beam"
    if re.fullmatch(r"twta?( (id|name|no\.?|number))?", h):
        return "twt"
    if h.startswith("peak directivity") or h.startswith("peak gain") or h.startswith("directivity"):
        return "peak"
    if re.match(r"twta? bw", h) or h.startswith("twt bandwidth"):
        return "twt_bw"
    if h.startswith("beam bw") or h.startswith("beam bandwidth"):
        return "beam_bw"
    if "freq" in h:
        return "freq"
    if h.startswith("polari"):
        return "pol"
    return None


def fill_template(template: str, out_path: str, plan: DirectionPlan, peaks: dict[int, float],
                  lb_cfg: dict) -> int:
    shutil.copyfile(template, out_path)
    wb = load_workbook(out_path)
    ws = wb.worksheets[0]
    hdr_row = next((r for r in range(1, 21)
                    if any(_role(c.value) == "beam" for c in ws[r])), None)
    if hdr_row is None:
        raise ValueError(f"{template}: no 'Beam' header found in the first 20 rows")
    cols = {c.column: c.value for c in ws[hdr_row] if c.value is not None}

    beam_fmt = lb_cfg.get("beam_label", "B{n}")
    twt_fmt = lb_cfg.get("twt_label", "TWT{n}")
    values = {_norm(k): v for k, v in (lb_cfg.get("values") or {}).items()}
    twt_no = {t.name: i for i, t in enumerate(plan.twtas, 1)}
    twt_span = {t.name: round((t.f_stop_ghz - t.f_start_ghz) * 1000, 3) for t in plan.twtas}

    # Clear old data rows under the header.
    for r in range(hdr_row + 1, ws.max_row + 1):
        for c in cols:
            ws.cell(r, c).value = None

    rows = sorted(plan.assignments, key=lambda a: a.beam)
    for k, a in enumerate(rows):
        r = hdr_row + 1 + k
        for c, header in cols.items():
            role = _role(header)
            if role == "beam":
                v = beam_fmt.format(n=a.beam)
            elif role == "twt":
                v = twt_fmt.format(n=twt_no[a.twta])
            elif role == "peak":
                v = peaks.get(a.beam)
            elif role == "twt_bw":
                v = twt_span[a.twta]
            elif role == "beam_bw":
                v = a.bw_mhz
            elif role == "freq":
                v = round(a.fc_ghz * 1000, 3)
            elif role == "pol":
                v = a.pol
            else:
                v = values.get(_norm(header))
                if isinstance(v, dict):
                    v = v.get(a.beam, v.get(str(a.beam)))
            if isinstance(v, str) and v.startswith("="):
                v = v.replace("{row}", str(r))          # formulas may reference their own row
            ws.cell(r, c).value = v
    wb.save(out_path)
    return len(rows)
