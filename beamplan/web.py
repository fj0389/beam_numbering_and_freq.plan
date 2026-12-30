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

from .cli import parse_beam_bw, parse_ranges, run_config
from .contour_image import PROJECTIONS
from .gxt import NUMBERING_RULES

WORK_ROOT = os.path.join(os.path.expanduser("~"), ".beamplan_web")

DEFAULTS = {
    "project": "Multibeam frequency plan",
    "sat_lon": "",
    "numbering": "contour_order",
    "beam_order": "",
    "img_use": "on",
    "img_projection": "auto",
    "img_lines": "coloured",
    "img_label": "{n}",
    "img_colour": "#000000",
    "img_refs": "",
    "cov_level": "-5",
    "cov_mode": "contour",
    "ci_thr": "20",
    "rtn_enabled": "on",
    "rtn_pol_mode": "opposite_of_fwd",
    "gw_enabled": "",
    "gw_band": "Ka",
    "gw_up": "27.5-30.0",
    "gw_down": "17.7-20.2",
    "gw_pol_mode": "auto",
    "gw_pols": "RHCP,LHCP",
    "gw_guard": "0",
    "gw_spare": "1",
    "gw_sep": "500",
    "gw_buffer": "100",
    "gw_sites": "",
}
GW_BAND_RANGES = {"Ka": ("27.5-30.0", "17.7-20.2"), "QV": ("47.2-50.2, 50.4-51.4", "37.5-42.5")}
for _d, _band, _bw in (("fwd", "17.7-20.2", "1100"), ("rtn", "27.5-30.0", "1150")):
    DEFAULTS.update({
        f"{_d}_ranges": _band, f"{_d}_pols": "RHCP,LHCP", f"{_d}_ntwta": "8",
        f"{_d}_twta_bw": _bw, f"{_d}_spacing": "200", f"{_d}_shared_mode": "equal",
        f"{_d}_shared_bw": "", f"{_d}_ded_bw": "", f"{_d}_ded_beams": "", f"{_d}_shr_beams": "",
        f"{_d}_gateways": "", f"{_d}_n_ded": "", f"{_d}_per_shared": "", f"{_d}_beam_bw": "",
    })
DEFAULTS["rtn_ntwta"] = "2"          # typical payload: 8 FWD TWTAs, 2 RTN TWTAs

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
 <label>Contour plot image (optional)<input type="file" name="img" accept=".png,.jpg,.jpeg"></label>
 <label><span></span><small>PNG / JPEG, e.g. exported from SatSoft: the tool writes the beam numbers on it.
 {% if have.img %}Using previous upload: {{have.img}} <input type="checkbox" name="img_use" {{'checked' if v.img_use}}> use it{% endif %}</small></label>
</fieldset>
<fieldset><legend>General</legend>
 <label>Project name<input type="text" name="project" value="{{v.project}}"></label>
 <label>Satellite longitude (°E)<input type="text" name="sat_lon" value="{{v.sat_lon}}" placeholder="from GXT file"></label>
 <label>Beam numbering<select name="numbering">
  {% for k, t in numbering_rules.items() %}<option value="{{k}}" {{'selected' if v.numbering==k}}>{{t}}</option>{% endfor %}</select></label>
 <label>Custom order (GXT [Bn] numbers)<input type="text" name="beam_order" value="{{v.beam_order}}" placeholder="only for custom order"><small>new beam 1 first, e.g. 6, 1, 2, 7, 11, …</small></label>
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
 <label>Dedicated TWTAs (one beam each)<input type="number" min="0" name="{{d}}_n_ded" value="{{v[d+'_n_ded']}}" placeholder="tool decides"></label>
 <label>Beams per shared TWTA (maximum)<input type="number" min="2" name="{{d}}_per_shared" value="{{v[d+'_per_shared']}}" placeholder="tool decides"><small>empty = beams spread evenly over all TWTAs. With a count, only the TWTAs needed are used; the rest are reported as spare</small></label>
 <label>Shared-beam bandwidth<select name="{{d}}_shared_mode">
  <option value="equal" {{'selected' if v[d+'_shared_mode']=='equal'}}>equal: (TWTA BW − spacings) / beams</option>
  <option value="user" {{'selected' if v[d+'_shared_mode']=='user'}}>user-specified</option></select></label>
 <label>User shared bandwidths (MHz)<input type="text" name="{{d}}_shared_bw" value="{{v[d+'_shared_bw']}}"><small>one value = every shared beam (e.g. 450); a list = one per beam on each shared TWTA (600, 300); lists separated by ";" = one per TWTA</small></label>
 <label>Dedicated-beam bandwidth (MHz)<input type="text" name="{{d}}_ded_bw" value="{{v[d+'_ded_bw']}}" placeholder="TWTA max"></label>
 <label>Per-beam bandwidth (MHz, optional)<input type="text" id="{{d}}_beam_bw" name="{{d}}_beam_bw" value="{{v[d+'_beam_bw']}}" placeholder="e.g. 3=300, 7=200"><small>beam number = MHz; overrides the values above for those beams</small></label>
 <label>Beam numbers that must be dedicated<input type="text" name="{{d}}_ded_beams" value="{{v[d+'_ded_beams']}}" placeholder="optional, e.g. 1, 5"><small>beam numbers, not a count</small></label>
 <label>Beam numbers that must be shared<input type="text" name="{{d}}_shr_beams" value="{{v[d+'_shr_beams']}}" placeholder="optional, e.g. 2, 9"></label>
 <label>Gateway rows on drawing (optional)<input type="text" name="{{d}}_gateways" value="{{v[d+'_gateways']}}"><small>e.g. GW1 RHCP 17.7-18.7; GW2 LHCP 17.7-18.9</small></label>
</fieldset>
{% endfor %}
</div>
<fieldset><legend>Contour plot image (numbering on your own picture)</legend>
 <label>Picture projection<select name="img_projection">
  <option value="auto" {{'selected' if v.img_projection=='auto'}}>auto-detect</option>
  {% for k, t in projections.items() %}<option value="{{k}}" {{'selected' if v.img_projection==k}}>{{t}}</option>{% endfor %}</select></label>
 <label>Contour line colour<select name="img_lines">
  <option value="coloured" {{'selected' if v.img_lines=='coloured'}}>coloured lines</option>
  <option value="dark" {{'selected' if v.img_lines=='dark'}}>black / dark lines</option>
  <option value="any" {{'selected' if v.img_lines=='any'}}>any</option></select></label>
 <label>Label<select name="img_label">
  <option value="{n}" {{'selected' if v.img_label=='{n}'}}>1, 2, 3 …</option>
  <option value="B{n}" {{'selected' if v.img_label=='B{n}'}}>B1, B2, B3 …</option></select></label>
 <label>Label colour<input type="color" name="img_colour" value="{{v.img_colour}}"></label>
 <label>Reference points (optional)<input type="text" id="img_refs" name="img_refs" value="{{v.img_refs}}" placeholder="automatic alignment"><small>only if automatic alignment fails: "pixel x, pixel y, lon, lat" separated by ";" (at least 2), or click points on the alignment-check picture in the results. With reference points, "auto-detect" means a lon/lat map: choose the projection if it is not one</small></label>
</fieldset>
<fieldset><legend>Gateway (feeder) frequency plan <input type="checkbox" name="gw_enabled" {{'checked' if v.gw_enabled}}></legend>
 <label>Gateway band<select name="gw_band" id="gw_band" onchange="gwBand(this.value)">
  <option value="Ka" {{'selected' if v.gw_band=='Ka'}}>Ka FSS</option>
  <option value="QV" {{'selected' if v.gw_band=='QV'}}>Q/V</option></select></label>
 <label>GW uplink ranges, FWD feeder (GHz)<input type="text" id="gw_up" name="gw_up" value="{{v.gw_up}}"><small>default for the band; edit as needed</small></label>
 <label>GW downlink ranges, RTN feeder (GHz)<input type="text" id="gw_down" name="gw_down" value="{{v.gw_down}}"></label>
 <label>Polarisation use<select name="gw_pol_mode">
  <option value="auto" {{'selected' if v.gw_pol_mode=='auto'}}>auto: choose the optimum</option>
  <option value="dual" {{'selected' if v.gw_pol_mode=='dual'}}>split across both polarisations</option>
  <option value="single" {{'selected' if v.gw_pol_mode=='single'}}>same (single) polarisation</option></select></label>
 <label>Gateway polarisations<select name="gw_pols">
  <option value="RHCP,LHCP" {{'selected' if v.gw_pols=='RHCP,LHCP'}}>RHCP / LHCP</option>
  <option value="LHCP,RHCP" {{'selected' if v.gw_pols=='LHCP,RHCP'}}>LHCP / RHCP</option>
  <option value="V,H" {{'selected' if v.gw_pols=='V,H'}}>V / H</option>
  <option value="H,V" {{'selected' if v.gw_pols=='H,V'}}>H / V</option></select></label>
 <label>Guard between TWTA blocks (MHz)<input type="number" step="any" min="0" name="gw_guard" value="{{v.gw_guard}}"></label>
 <label>Spare gateways (site proposal only)<input type="number" min="0" name="gw_spare" value="{{v.gw_spare}}"></label>
 <label>Min. distance between gateways (km)<input type="number" step="any" name="gw_sep" value="{{v.gw_sep}}"><small>used for site proposals when the GW band is the user band (Ka)</small></label>
 <label>Min. distance from user contours (km)<input type="number" step="any" name="gw_buffer" value="{{v.gw_buffer}}"></label>
 <label>Candidate sites (optional)<input type="text" name="gw_sites" value="{{v.gw_sites}}" placeholder="tool searches"><small>e.g. Doha 25.3 51.5; Muscat 23.6 58.4 (name lat lon)</small></label>
</fieldset>
<script>
const GW_BANDS = {{gw_bands|tojson}};
document.addEventListener('click', function (e) {
  const t = e.target;
  if (!t.classList || !t.classList.contains('pick')) return;
  const r = t.getBoundingClientRect();
  const x = Math.round((e.clientX - r.left) * t.naturalWidth / r.width);
  const y = Math.round((e.clientY - r.top) * t.naturalHeight / r.height);
  const ll = prompt('Pixel ' + x + ', ' + y + ' of the picture. Longitude and latitude of this point (e.g. 45, 30):');
  if (!ll) return;
  const f = document.getElementById('img_refs');
  f.value = (f.value.trim() ? f.value.trim() + '; ' : '') + x + ', ' + y + ', ' + ll.replace(/\s+/g, ' ').trim();
  f.scrollIntoView({behavior: 'smooth', block: 'center'});
});
function useSugg(d, txt) {
  const f = document.getElementById(d + '_beam_bw');
  const cur = {};
  (f.value || '').split(/[;,]/).forEach(p => { const m = p.match(/(\d+)\s*[=:]\s*([\d.]+)/); if (m) cur[m[1]] = m[2]; });
  txt.split(',').forEach(p => { const m = p.match(/(\d+)\s*=\s*([\d.]+)/); if (m) cur[m[1]] = m[2]; });
  f.value = Object.keys(cur).sort((a, b) => a - b).map(k => k + '=' + cur[k]).join(', ');
  f.scrollIntoView({behavior: 'smooth', block: 'center'});
}
function gwBand(b){document.getElementById('gw_up').value=GW_BANDS[b][0];document.getElementById('gw_down').value=GW_BANDS[b][1];}
</script>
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
  {% for nt in d.notes %}<div>ℹ {{nt}}</div>{% endfor %}
  {% for w in d.warnings %}<div class="bad">⚠ {{w}}</div>{% endfor %}
  {% if d.sugg %}
   <p><b>Bandwidth suggestions</b> (to clear co-channel overlap for beams below {{result.thr}} dB):</p>
   <table><tr><th>Beam</th><th>Now GHz</th><th>Now MHz</th><th>Suggested GHz</th><th>Suggested MHz</th><th>Reduction MHz</th><th>C/I now → after</th><th>Why</th></tr>
   {% for r in d.sugg %}<tr>{% for c in r %}<td>{{c}}</td>{% endfor %}</tr>{% endfor %}</table>
   {% if d.sugg_input %}<button type="button" onclick="useSugg('{{d.key}}', '{{d.sugg_input}}')">Use suggestions as per-beam bandwidths</button>
   <small> then press Run analysis again; the optimiser re-plans with these bandwidths</small>{% endif %}
  {% endif %}
 {% endfor %}
 {% if result.gw %}{% set g = result.gw %}
  <h3>Gateways: {{g.n}} active ({{g.mode}} polarisation: {{g.pols}}), {{g.band}}</h3>
  <table><tr><th>Option</th><th>Polarisations</th><th>Gateways needed</th><th>FWD feeder</th><th>RTN feeder</th><th>Smallest spare MHz</th><th>Chosen</th></tr>
  {% for o in g.options %}<tr><td>{{o[0]}}</td><td>{{o[1]}}</td><td>{{o[2]}}</td><td>{{o[3]}}</td><td>{{o[4]}}</td><td>{{o[5]}}</td><td>{{o[6]}}</td></tr>{% endfor %}</table>
  <table><tr><th>Feeder</th><th>GW</th><th>Pol</th><th>TWTA</th><th>Beams</th><th>Block MHz</th><th>GW start GHz</th><th>GW stop GHz</th></tr>
  {% for r in g.blocks %}<tr>{% for c in r %}<td>{{c}}</td>{% endfor %}</tr>{% endfor %}</table>
  {% if g.sites %}<table><tr><th>Site</th><th>Role</th><th>Lat</th><th>Lon</th><th>Nearest beam</th><th>km to its contour</th><th>On land</th></tr>
  {% for r in g.sites %}<tr>{% for c in r %}<td>{{c}}</td>{% endfor %}</tr>{% endfor %}</table>{% endif %}
  {% for w in g.notes %}<div class="bad">⚠ {{w}}</div>{% endfor %}
 {% endif %}
 <img src="/file/{{ws}}/{{result.run}}/{{result.png}}" alt="frequency plan preview">
 {% if result.gw_png %}<img src="/file/{{ws}}/{{result.run}}/{{result.gw_png}}" alt="gateway plan preview">{% endif %}
 {% if result.img %}{% set im = result.img %}
  <h3>Numbered contour plot: {% if im.ok %}<span class="ok">{{im.summary}}</span>{% else %}<span class="bad">{{im.summary}}</span>{% endif %}</h3>
  {% for w in im.warnings %}<div class="bad">⚠ {{w}}</div>{% endfor %}
  <img src="/file/{{ws}}/{{result.run}}/{{im.numbered}}" alt="numbered contour plot">
  <p>Alignment check (magenta = GXT contours, label = new number [GXT Bn]). If the magenta lines do not sit on the
  picture's contours, click two or more points on it whose longitude / latitude you know (e.g. grid crossings),
  then run again.</p>
  <img class="pick" src="/file/{{ws}}/{{result.run}}/{{im.check}}" alt="alignment check" title="click to add a reference point">
 {% endif %}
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
    for key in ("fwd_gxt", "rtn_gxt", "lb_tpl", "img"):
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
        "dedicated_twtas": int(f[f"{d}_n_ded"]) if f[f"{d}_n_ded"].strip() else None,
        "beams_per_shared_twta": int(f[f"{d}_per_shared"]) if f[f"{d}_per_shared"].strip() else None,
        "beam_bw_mhz": parse_beam_bw(f[f"{d}_beam_bw"]),
        "gateways": _gateways(f[f"{d}_gateways"]),
    }


def _sites(text: str) -> list[dict]:
    out = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(.*?)\s*(-?\d+(?:\.\d+)?)[\s,]+(-?\d+(?:\.\d+)?)", part)
        if not m:
            raise ValueError(f"cannot read candidate site '{part}'; write e.g. Doha 25.3 51.5")
        out.append({"name": m.group(1).strip() or f"Site{len(out) + 1}",
                    "lat": float(m.group(2)), "lon": float(m.group(3))})
    return out


def _refs(text: str) -> list[list[float]]:
    out = []
    for part in (text or "").split(";"):
        if not part.strip():
            continue
        v = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", part)]
        if len(v) != 4:
            raise ValueError(f"reference point '{part.strip()}': write pixel x, pixel y, lon, lat")
        out.append(v)
    if len(out) == 1:
        raise ValueError("give at least two reference points (or none for automatic alignment)")
    return out


def _gateway(f) -> dict:
    parse_ranges(f["gw_up"])
    parse_ranges(f["gw_down"])
    return {"enabled": True, "band": f["gw_band"], "uplink_ghz": f["gw_up"], "downlink_ghz": f["gw_down"],
            "pol_mode": f["gw_pol_mode"], "polarizations": f["gw_pols"].split(","),
            "guard_mhz": float(f["gw_guard"] or 0), "n_spare": int(f["gw_spare"] or 0),
            "min_separation_km": float(f["gw_sep"] or 500), "edge_buffer_km": float(f["gw_buffer"] or 100),
            "candidate_sites": _sites(f["gw_sites"])}


@app.get("/")
def index():
    ws = secrets.token_urlsafe(12)
    return render_template_string(PAGE, ws=ws, v=DEFAULTS, have={}, result=None, error=None, gw_bands=GW_BAND_RANGES,
                                  numbering_rules=NUMBERING_RULES, projections=PROJECTIONS)


@app.post("/run")
def run():
    ws = request.form.get("ws", "")
    ws_dir = _ws_dir(ws)
    os.makedirs(os.path.join(ws_dir, "uploads"), exist_ok=True)
    form = {k: request.form.get(k, "") for k in DEFAULTS}
    form["rtn_enabled"] = "on" if request.form.get("rtn_enabled") else ""
    form["gw_enabled"] = "on" if request.form.get("gw_enabled") else ""
    form["img_use"] = "on" if request.form.get("img_use") or (request.files.get("img") and
                                                              request.files["img"].filename) else ""

    for key in ("fwd_gxt", "rtn_gxt", "lb_tpl", "img"):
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
            "beam_order": _nums(form["beam_order"]) if form["numbering"] == "custom" else None,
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
        img = _upload_path(ws_dir, "img")
        if img and form["img_use"]:
            cfg["contour_image"] = {"path": img, "projection": form["img_projection"],
                                    "line_colour": form["img_lines"], "label_format": form["img_label"],
                                    "label_colour": form["img_colour"] or "#000000",
                                    "reference_points": _refs(form["img_refs"])}
        if form["gw_enabled"]:
            cfg["gateway"] = _gateway(form)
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
    return render_template_string(PAGE, ws=ws, v=form, have=have, result=result, error=error,
                                  gw_bands=GW_BAND_RANGES, numbering_rules=NUMBERING_RULES, projections=PROJECTIONS)


def _fmt_ci(v: float) -> str:
    return "no overlap" if v >= 99 else f"{v:.1f}"


def _summarise(res: dict, run_id: str, thr: float, log: str) -> dict:
    from .planner import suggestions_as_input
    from .excel_out import _nearest_cochannel
    labels = {"xlsx": "Excel plan", "vsdx": "Visio drawing", "png": "PNG preview",
              "lb_FWD": "FWD link-budget import", "gw_png": "Gateway plan PNG",
              "img_numbered": "Numbered contour plot", "img_check": "Alignment check"}
    files = [(labels.get(k, k), os.path.basename(p)) for k, p in res["paths"].items() if k != "img_numbered_png"]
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
        sugg = [[f"B{g['beam']}", f"{g['start_ghz']:.4f}-{g['stop_ghz']:.4f}", f"{g['bw_mhz']:g}",
                 f"{g['new_start_ghz']:.4f}-{g['new_stop_ghz']:.4f}" if g["new_bw_mhz"] else "-",
                 f"{g['new_bw_mhz']:g}" if g["new_bw_mhz"] else "-",
                 f"{g['reduction_mhz']:g}" if g["new_bw_mhz"] else "-",
                 _fmt_ci(g["ci_db"]) + " → " + (_fmt_ci(g["new_ci_db"]) if g["new_ci_db"] is not None else "-"),
                 g["reason"] if g["new_bw_mhz"] else g["action"]] for g in plan.suggestions]
        dirs.append({"name": name, "key": name.lower(), "rows": rows, "n_bad": bad, "warnings": plan.warnings,
                     "notes": plan.notes, "sugg": sugg, "sugg_input": suggestions_as_input(plan.suggestions)})
    out = {"run": run_id, "files": files, "png": os.path.basename(res["paths"]["png"]),
           "dirs": dirs, "thr": thr, "log": log, "gw": None, "gw_png": None, "img": None}
    ir = res.get("image")
    if ir:
        fit = ir["fit"]
        out["img"] = {
            "numbered": os.path.basename(ir["paths"]["numbered"]),
            "check": os.path.basename(ir["paths"]["check"]), "ok": fit.ok, "warnings": fit.warnings,
            "summary": (f"automatic alignment, {PROJECTIONS[fit.projection]}, "
                        f"{fit.match_fraction:.0%} of GXT contour points on the picture's lines"
                        if fit.method == "auto" else
                        f"aligned with reference points, {PROJECTIONS[fit.projection]}"
                        + (f", residual {fit.median_px:.1f} px" if fit.median_px == fit.median_px else "")),
        }
    gp = res.get("gateway")
    if gp:
        out["gw_png"] = os.path.basename(res["paths"]["gw_png"]) if "gw_png" in res["paths"] else None
        blocks = []
        for d, fp in gp.feeders.items():
            for x in sorted(fp.placed, key=lambda q: (q.gw, q.pol, q.f_start_ghz)):
                blocks.append([f"{fp.link} ({d})", f"GW{x.gw}", x.pol, x.block.twta,
                               ", ".join(f"B{b}" for b in x.block.beams), f"{x.block.width_mhz:g}",
                               f"{x.f_start_ghz:.4f}", f"{x.f_stop_ghz:.4f}"])
        notes = list(gp.warnings)
        if gp.mismatched_beams:
            notes.append("beams on different gateways in FWD and RTN: "
                         + ", ".join(f"B{b}" for b in gp.mismatched_beams))
        out["gw"] = {
            "n": gp.n_active, "mode": gp.pol_mode_used, "pols": " / ".join(gp.pols_used),
            "band": {"Ka": "Ka FSS", "QV": "Q/V"}.get(gp.cfg.band, gp.cfg.band),
            "options": [[o["mode"], " / ".join(o["pols"]), o["n_gw"], o["n_fwd"], o["n_rtn"],
                         f"{o['margin_mhz']:g}", "Yes" if o["mode"] == gp.pol_mode_used else ""]
                        for o in gp.options],
            "blocks": blocks,
            "sites": [[s.name, s.role, f"{s.lat:.2f}", f"{s.lon:.2f}",
                       f"B{s.nearest_beam}" if s.nearest_beam else "", f"{s.edge_distance_km:.0f}",
                       "" if s.on_land is None else ("Yes" if s.on_land else "No")] for s in gp.sites],
            "notes": notes,
        }
    return out


@app.get("/file/<ws>/<run_id>/<name>")
def file(ws, run_id, name):
    if not re.fullmatch(r"run\d+", run_id):
        abort(404)
    return send_from_directory(os.path.join(_ws_dir(ws), run_id), name,
                               as_attachment=not name.lower().endswith((".png", ".jpg", ".jpeg")))


def main(host: str = "127.0.0.1", port: int = 8050, open_browser: bool = True):
    os.makedirs(WORK_ROOT, exist_ok=True)
    url = f"http://{host}:{port}/"
    print(f"beamplan web interface: {url}  (press Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
