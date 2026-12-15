"""Browser interface: python -m beamplan.web  (opens http://127.0.0.1:8050)

Runs locally on your PC: files you upload stay on this computer, in a work folder under
the user's home directory (~/.beamplan_web). The page collects every input, runs the same
analysis as the command line, shows the plan and offers the Excel / Visio / PNG / link-budget
files for download.
"""
from __future__ import annotations

import os
import re
import secrets
import threading
import webbrowser

from flask import Flask, abort, render_template_string, request, send_from_directory
from werkzeug.utils import secure_filename

from .cli import parse_ranges, run_config

WORK_ROOT = os.path.join(os.path.expanduser("~"), ".beamplan_web")

DEFAULTS = {
    "project": "Multibeam frequency plan",
    "sat_lon": "",
    "numbering": "contour_order",
    "cov_level": "-5",
    "cov_mode": "contour",
    "ci_thr": "20",
    "rtn_enabled": "on",
    "rtn_pol_mode": "opposite_of_fwd",
}
for _d, _band, _bw in (("fwd", "17.7-20.2", "1100"), ("rtn", "27.5-30.0", "1150")):
    DEFAULTS.update({
        f"{_d}_ranges": _band, f"{_d}_pols": "RHCP,LHCP", f"{_d}_ntwta": "8",
        f"{_d}_twta_bw": _bw, f"{_d}_spacing": "200", f"{_d}_shared_mode": "equal",
        f"{_d}_shared_bw": "", f"{_d}_ded_bw": "", f"{_d}_ded_beams": "", f"{_d}_shr_beams": "",
        f"{_d}_gateways": "",
    })

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>beamplan: C/I analysis and frequency plan</title>
<style>
 :root{--navy:#002060;--blue:#00B0F0;--bg:#f5f7fa;--line:#d0d7e2}
 *{box-sizing:border-box} body{margin:0;font:14px/1.4 Segoe UI,Calibri,Arial,sans-serif;background:var(--bg);color:#1b1f24}
 header{background:var(--navy);color:#fff;padding:12px 24px;font-size:18px;font-weight:600}
 main{display:grid;grid-template-columns:minmax(560px,640px) 1fr;gap:20px;padding:20px 24px}
 fieldset{background:#fff;border:1px solid var(--line);border-radius:6px;margin:0 0 14px;padding:10px 14px 12px}
 legend{font-weight:600;color:var(--navy);padding:0 4px}
 label{display:grid;grid-template-columns:230px 1fr;align-items:center;gap:8px;margin:5px 0}
 label small{grid-column:2;color:#5b6470;margin-top:-4px}
 input[type=text],input[type=number],select{width:100%;padding:5px 7px;border:1px solid #b8c2d0;border-radius:4px;font:inherit}
 .dirs{display:grid;grid-template-columns:1fr 1fr;gap:12px}
 .dirs fieldset label{grid-template-columns:1fr;gap:2px} .dirs fieldset label small{grid-column:1;margin:0}
 button{background:var(--navy);color:#fff;border:0;border-radius:4px;padding:9px 22px;font:600 15px inherit;cursor:pointer}
 button:disabled{opacity:.5}
 .err{background:#fde8e8;border:1px solid #e0a0a0;color:#8a1010;padding:10px;border-radius:6px;white-space:pre-wrap}
 .ok{color:#1d6b2a;font-weight:600} .bad{color:#b00020;font-weight:600}
 table{border-collapse:collapse;background:#fff;margin:6px 0 16px;font-size:13px}
 th,td{border:1px solid var(--line);padding:3px 7px;text-align:center} th{background:var(--navy);color:#fff}
 .dl a{display:inline-block;margin:0 8px 8px 0;padding:6px 12px;background:#fff;border:1px solid var(--navy);border-radius:4px;color:var(--navy);text-decoration:none}
 .files{color:#5b6470;font-size:12px} img{max-width:100%;border:1px solid var(--line);background:#fff}
 pre{background:#fff;border:1px solid var(--line);padding:8px;font-size:12px;white-space:pre-wrap}
</style></head><body>
<header>beamplan &mdash; beam C/I analysis &amp; frequency plan</header>
<main>
<form method="post" action="/run" enctype="multipart/form-data" onsubmit="document.getElementById('go').disabled=true;document.getElementById('go').textContent='Running…'">
<input type="hidden" name="ws" value="{{ws}}">
<fieldset><legend>GXT files</legend>
 <label>FWD pattern (TX gain / EIRP)<input type="file" name="fwd_gxt" accept=".gxt"></label>
 {% if have.fwd_gxt %}<label><span></span><small>using previous upload: {{have.fwd_gxt}}</small></label>{% endif %}
 <label>RTN pattern (RX gain / G/T)<input type="file" name="rtn_gxt" accept=".gxt"></label>
 <label><span></span><small>{% if have.rtn_gxt %}using previous upload: {{have.rtn_gxt}}{% else %}empty = use the FWD file{% endif %}</small></label>
 <label>Link-budget import template (optional)<input type="file" name="lb_tpl" accept=".xlsx"></label>
 {% if have.lb_tpl %}<label><span></span><small>using previous upload: {{have.lb_tpl}}</small></label>{% endif %}
</fieldset>
<fieldset><legend>General</legend>
 <label>Project name<input type="text" name="project" value="{{v.project}}"></label>
 <label>Satellite longitude (°E)<input type="text" name="sat_lon" value="{{v.sat_lon}}" placeholder="from GXT file"></label>
 <label>Beam numbering<select name="numbering">
  <option value="contour_order" {{'selected' if v.numbering=='contour_order'}}>ascending contour order in GXT</option>
  <option value="boresight" {{'selected' if v.numbering=='boresight'}}>GXT [Bn] numbers</option></select></label>
 <label>Edge of coverage (dB rel. peak)<input type="number" step="0.5" name="cov_level" value="{{v.cov_level}}"></label>
 <label>Coverage definition<select name="cov_mode">
  <option value="contour" {{'selected' if v.cov_mode=='contour'}}>inside the EOC contour</option>
  <option value="overlap" {{'selected' if v.cov_mode=='overlap'}}>overlap: up to the beam cross-over</option></select></label>
 <label>C/I requirement (dB)<input type="number" step="0.5" name="ci_thr" value="{{v.ci_thr}}"></label>
</fieldset>
<div class="dirs">
{% for d, title in (('fwd','FWD (user downlink)'),('rtn','RTN (user uplink)')) %}
<fieldset><legend>{{title}}{% if d=='rtn' %} <input type="checkbox" name="rtn_enabled" {{'checked' if v.rtn_enabled}}>{% endif %}</legend>
 <label>Allowed frequency ranges (GHz)<input type="text" name="{{d}}_ranges" value="{{v[d+'_ranges']}}"><small>e.g. 19.2-20.2 or 18.8-19.3, 19.7-20.2</small></label>
 <label>Polarizations<select name="{{d}}_pols">
  <option value="RHCP,LHCP" {{'selected' if v[d+'_pols']=='RHCP,LHCP'}}>RHCP / LHCP</option>
  <option value="LHCP,RHCP" {{'selected' if v[d+'_pols']=='LHCP,RHCP'}}>LHCP / RHCP</option>
  <option value="V,H" {{'selected' if v[d+'_pols']=='V,H'}}>V / H</option>
  <option value="H,V" {{'selected' if v[d+'_pols']=='H,V'}}>H / V</option></select></label>
 {% if d=='rtn' %}<label>RTN polarization vs FWD<select name="rtn_pol_mode">
  <option value="opposite_of_fwd" {{'selected' if v.rtn_pol_mode=='opposite_of_fwd'}}>opposite of FWD</option>
  <option value="same_as_fwd" {{'selected' if v.rtn_pol_mode=='same_as_fwd'}}>same as FWD</option>
  <option value="independent" {{'selected' if v.rtn_pol_mode=='independent'}}>independent</option></select></label>{% endif %}
 <label>Number of TWTAs<input type="number" min="1" name="{{d}}_ntwta" value="{{v[d+'_ntwta']}}"></label>
 <label>TWTA max bandwidth (MHz)<input type="number" step="any" name="{{d}}_twta_bw" value="{{v[d+'_twta_bw']}}"></label>
 <label>Spacing between shared beams (MHz)<input type="number" step="any" name="{{d}}_spacing" value="{{v[d+'_spacing']}}"></label>
 <label>Shared-beam bandwidth<select name="{{d}}_shared_mode">
  <option value="equal" {{'selected' if v[d+'_shared_mode']=='equal'}}>equal: (TWTA BW − spacing) / 2</option>
  <option value="user" {{'selected' if v[d+'_shared_mode']=='user'}}>user-specified</option></select></label>
 <label>User shared bandwidths (MHz)<input type="text" name="{{d}}_shared_bw" value="{{v[d+'_shared_bw']}}"><small>e.g. 600, 300 (all shared TWTAs) or 600,300; 450,450; … (one per TWTA)</small></label>
 <label>Dedicated-beam bandwidth (MHz)<input type="text" name="{{d}}_ded_bw" value="{{v[d+'_ded_bw']}}" placeholder="TWTA max"></label>
 <label>Beams forced dedicated<input type="text" name="{{d}}_ded_beams" value="{{v[d+'_ded_beams']}}" placeholder="tool decides"></label>
 <label>Beams forced shared<input type="text" name="{{d}}_shr_beams" value="{{v[d+'_shr_beams']}}" placeholder="tool decides"></label>
 <label>Gateway rows on drawing (optional)<input type="text" name="{{d}}_gateways" value="{{v[d+'_gateways']}}"><small>e.g. GW1 RHCP 17.7-18.7; GW2 LHCP 17.7-18.9</small></label>
</fieldset>
{% endfor %}
</div>
<button id="go" type="submit">Run analysis</button>
</form>

<section>
{% if error %}<div class="err"><b>Could not run:</b> {{error}}</div>{% endif %}
{% if result %}
 <h2>Results</h2>
 <div class="dl">{% for label, f in result.files %}<a href="/file/{{ws}}/{{result.run}}/{{f}}">⬇ {{label}}</a>{% endfor %}</div>
 {% for d in result.dirs %}
  <h3>{{d.name}}: {% if d.n_bad == 0 %}<span class="ok">all beams meet {{result.thr}} dB</span>{% else %}<span class="bad">{{d.n_bad}} beam(s) below {{result.thr}} dB</span>{% endif %}</h3>
  <table><tr><th>Beam</th><th>Pol</th><th>TWTA</th><th>Shared</th><th>Start GHz</th><th>Stop GHz</th><th>BW MHz</th><th>C/I dB</th><th>Nearest co-channel beam</th></tr>
  {% for r in d.rows %}<tr><td>{{r[0]}}</td><td>{{r[1]}}</td><td>{{r[2]}}</td><td>{{r[3]}}</td><td>{{r[4]}}</td><td>{{r[5]}}</td><td>{{r[6]}}</td><td class="{{'bad' if r[9] else ''}}">{{r[7]}}</td><td>{{r[8]}}</td></tr>{% endfor %}
  </table>
  {% for w in d.warnings %}<div class="bad">⚠ {{w}}</div>{% endfor %}
 {% endfor %}
 <img src="/file/{{ws}}/{{result.run}}/{{result.png}}" alt="frequency plan preview">
 <pre>{{result.log}}</pre>
{% elif not error %}
 <p>Upload the GXT file(s), set the allowed frequency ranges and payload parameters, then press <b>Run analysis</b>.</p>
{% endif %}
</section>
</main></body></html>
"""

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024


def _ws_dir(ws: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", ws or ""):
        abort(400)
    return os.path.join(WORK_ROOT, ws)


def _have(ws_dir: str) -> dict:
    out = {}
    for key in ("fwd_gxt", "rtn_gxt", "lb_tpl"):
        marker = os.path.join(ws_dir, key + ".name")
        if os.path.exists(marker):
            with open(marker, encoding="utf-8") as fh:
                out[key] = fh.read().strip()
    return out


def _upload_path(ws_dir: str, key: str) -> str | None:
    have = _have(ws_dir)
    return os.path.join(ws_dir, "uploads", have[key]) if key in have else None


def _nums(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", text or "")]


def _floats(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text or "")]


def _gateways(text: str) -> list[dict]:
    out = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\S+)\s+(\S+)\s+(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", part)
        if not m:
            raise ValueError(f"cannot read gateway '{part}'; write e.g. GW1 RHCP 17.7-18.7")
        out.append({"name": m.group(1), "pol": m.group(2).upper(),
                    "start_ghz": float(m.group(3)), "stop_ghz": float(m.group(4))})
    return out


def _direction(f, d: str) -> dict:
    pols = f[f"{d}_pols"].split(",")
    shared_mode = f[f"{d}_shared_mode"]
    shared_bw = None
    if shared_mode == "user":
        groups = [g for g in f[f"{d}_shared_bw"].split(";") if g.strip()]
        lists = [_floats(g) for g in groups]
        if not lists or not all(lists):
            raise ValueError(f"{d.upper()}: enter the user shared bandwidths, e.g. 600, 300")
        shared_bw = lists[0] if len(lists) == 1 else lists
    ded = f[f"{d}_ded_bw"].strip()
    parse_ranges(f[f"{d}_ranges"])          # validate early for a clear message
    return {
        "band_ghz": f[f"{d}_ranges"], "polarizations": pols,
        "n_twta": int(f[f"{d}_ntwta"]), "twta_max_bw_mhz": float(f[f"{d}_twta_bw"]),
        "shared_spacing_mhz": float(f[f"{d}_spacing"] or 0), "twta_alignment": "auto",
        "shared_bw_mode": shared_mode, "shared_bw_mhz": shared_bw,
        "dedicated_bw_mhz": float(ded) if ded else None,
        "dedicated_beams": _nums(f[f"{d}_ded_beams"]), "shared_beams": _nums(f[f"{d}_shr_beams"]),
        "gateways": _gateways(f[f"{d}_gateways"]),
    }


@app.get("/")
def index():
    ws = secrets.token_urlsafe(12)
    return render_template_string(PAGE, ws=ws, v=DEFAULTS, have={}, result=None, error=None)


@app.post("/run")
def run():
    ws = request.form.get("ws", "")
    ws_dir = _ws_dir(ws)
    os.makedirs(os.path.join(ws_dir, "uploads"), exist_ok=True)
    form = {k: request.form.get(k, "") for k in DEFAULTS}
    form["rtn_enabled"] = "on" if request.form.get("rtn_enabled") else ""

    for key in ("fwd_gxt", "rtn_gxt", "lb_tpl"):
        fs = request.files.get(key)
        if fs and fs.filename:
            name = secure_filename(fs.filename) or key
            fs.save(os.path.join(ws_dir, "uploads", name))
            with open(os.path.join(ws_dir, key + ".name"), "w", encoding="utf-8") as fh:
                fh.write(name)
    have = _have(ws_dir)
    error = result = None
    try:
        fwd_gxt = _upload_path(ws_dir, "fwd_gxt")
        if not fwd_gxt:
            raise ValueError("upload the FWD GXT file")
        rtn_gxt = _upload_path(ws_dir, "rtn_gxt") or fwd_gxt
        cfg = {
            "project": form["project"] or "Frequency plan",
            "gxt": {"fwd": fwd_gxt, "rtn": rtn_gxt},
            "satellite_longitude": float(form["sat_lon"]) if form["sat_lon"].strip() else None,
            "beam_numbering": form["numbering"],
            "analysis": {"coverage_level_db": float(form["cov_level"]), "coverage_mode": form["cov_mode"],
                         "ci_threshold_db": float(form["ci_thr"]), "sidelobe_floor_db": None,
                         "grid_step_deg": 0.05},
            "optimiser": {"iterations": 4000, "restarts": 6, "seed": 1},
            "fwd": _direction(form, "fwd"),
            "output": {"basename": re.sub(r"[^A-Za-z0-9_-]+", "_", form["project"]).strip("_") or "plan",
                       "tick_ghz": 0.5},
        }
        if form["rtn_enabled"]:
            cfg["rtn"] = _direction(form, "rtn")
            cfg["rtn"]["pol_mode"] = form["rtn_pol_mode"]
        tpl = _upload_path(ws_dir, "lb_tpl")
        if tpl:
            cfg["link_budget"] = {"templates": {"fwd": tpl}}
        run_id = f"run{len([x for x in os.listdir(ws_dir) if x.startswith('run')]) + 1}"
        out_dir = os.path.join(ws_dir, run_id)
        lines: list[str] = []
        res = run_config(cfg, ws_dir, out_dir, log=lambda *a: lines.append(" ".join(map(str, a))))
        result = _summarise(res, run_id, float(form["ci_thr"]), "\n".join(lines))
    except (ValueError, KeyError, FileNotFoundError) as e:
        error = str(e)
    return render_template_string(PAGE, ws=ws, v=form, have=have, result=result, error=error)


def _summarise(res: dict, run_id: str, thr: float, log: str) -> dict:
    from .excel_out import _nearest_cochannel
    labels = {"xlsx": "Excel plan", "vsdx": "Visio drawing", "png": "PNG preview",
              "lb_FWD": "FWD link-budget import"}
    files = [(labels.get(k, k), os.path.basename(p)) for k, p in res["paths"].items()]
    dirs = []
    for name, plan in res["plans"].items():
        rows, bad = [], 0
        for a in sorted(plan.assignments, key=lambda a: a.beam):
            ci = plan.ci_agg[a.beam]
            low = ci < thr
            bad += low
            rows.append([f"B{a.beam}", a.pol, a.twta, "Yes" if a.shared else "No",
                         f"{a.f_start_ghz:.4f}", f"{a.f_stop_ghz:.4f}", f"{a.bw_mhz:g}",
                         "no overlap" if ci >= 99 else f"{ci:.2f}", _nearest_cochannel(plan, a.beam), low])
        dirs.append({"name": name, "rows": rows, "n_bad": bad, "warnings": plan.warnings})
    return {"run": run_id, "files": files, "png": os.path.basename(res["paths"]["png"]),
            "dirs": dirs, "thr": thr, "log": log}


@app.get("/file/<ws>/<run_id>/<name>")
def file(ws, run_id, name):
    if not re.fullmatch(r"run\d+", run_id):
        abort(404)
    return send_from_directory(os.path.join(_ws_dir(ws), run_id), name,
                               as_attachment=not name.endswith(".png"))


def main(host: str = "127.0.0.1", port: int = 8050, open_browser: bool = True):
    os.makedirs(WORK_ROOT, exist_ok=True)
    url = f"http://{host}:{port}/"
    print(f"beamplan web interface: {url}  (press Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
