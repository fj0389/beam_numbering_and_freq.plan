"""Smoke tests: python -m pytest tests"""
import os
import zipfile

import numpy as np
import pytest

from beamplan.gxt import parse_gxt
from beamplan.pattern import BeamModel, to_sat_angles
from beamplan.cli import run

HERE = os.path.dirname(__file__)
GXT = os.path.join(HERE, "..", "examples", "Siltasat_12beams_rx_gain_v3.gxt")
CFG = os.path.join(HERE, "..", "examples", "siltasat_12beam_ka.yaml")
TX = os.path.join(HERE, "..", "examples", "Siltasat_12beams_tx_gain_v3.gxt")
TPL = os.path.join(HERE, "..", "examples", "fwd_user_beams_template_2.xlsx")

# The example GXT files and template are not in the public repository; put them in
# examples/ to run these tests.
pytestmark = pytest.mark.skipif(
    not all(os.path.exists(p) for p in (GXT, TX, TPL)),
    reason="example GXT files / link-budget template not present in examples/")


def test_parse_assigns_four_contours_per_beam():
    g = parse_gxt(GXT)
    assert len(g.beams) == 12
    assert all(len(b.contours) == 4 for b in g.beams)


def test_model_reproduces_contours():
    g = parse_gxt(GXT)
    for b in g.beams:
        m = BeamModel(b, 46.0, -30)
        for c in b.contours:
            u, v = to_sat_angles(c.lon, c.lat, 46.0)
            assert np.allclose(m.rel_gain(u, v), c.level_db, atol=0.05)


def test_end_to_end(tmp_path):
    r = run(CFG, str(tmp_path), quiet=True)
    fwd = r["plans"]["FWD"]
    assert len(fwd.assignments) == 12
    assert sum(len(t.beams) == 2 for t in fwd.twtas) == 4      # 12 beams / 8 TWTAs
    assert {a.bw_mhz for a in fwd.assignments if a.shared} == {450}
    for p in r["paths"].values():
        assert os.path.getsize(p) > 0
    assert "visio/pages/page1.xml" in zipfile.ZipFile(r["paths"]["vsdx"]).namelist()


def test_user_shared_bandwidth(tmp_path):
    import yaml
    cfg = yaml.safe_load(open(CFG))
    cfg["gxt"] = os.path.abspath(GXT)
    cfg["link_budget"]["templates"] = {}
    cfg["optimiser"] = {"iterations": 300, "restarts": 1, "seed": 1}
    cfg["fwd"].update(shared_bw_mode="user", shared_bw_mhz=[600, 300])
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    plan = run(str(p), str(tmp_path), quiet=True)["plans"]["FWD"]
    for t in plan.twtas:
        if len(t.beams) == 2:
            bws = [a.bw_mhz for a in plan.assignments if a.twta == t.name]
            assert bws == [600, 300]


def test_link_budget_template(tmp_path):
    from openpyxl import load_workbook
    r = run(CFG, str(tmp_path), quiet=True)
    ws = load_workbook(r["paths"]["lb_FWD"]).active
    rows = list(ws.iter_rows(min_row=3, values_only=True))
    assert [x[0] for x in rows] == [f"B{n}" for n in range(1, 13)]
    assert all(x[7] in (450, 1100) and x[9] in ("RHCP", "LHCP") for x in rows)


def test_visio_shape_order_and_ranges(tmp_path):
    import yaml
    from beamplan.visio_out import check_order
    cfg = yaml.safe_load(open(CFG))
    cfg["gxt"] = {"fwd": os.path.abspath(TX), "rtn": os.path.abspath(GXT)}
    cfg["link_budget"]["templates"] = {}
    cfg["optimiser"] = {"iterations": 300, "restarts": 1, "seed": 1}
    cfg["fwd"].update(band_ghz="18.8-19.3, 19.7-20.2", twta_max_bw_mhz=500, shared_spacing_mhz=50)
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    r = run(str(p), str(tmp_path), quiet=True)
    for a in r["plans"]["FWD"].assignments:
        assert (18.8 - 1e-9 <= a.f_start_ghz and a.f_stop_ghz <= 19.3 + 1e-9) or \
               (19.7 - 1e-9 <= a.f_start_ghz and a.f_stop_ghz <= 20.2 + 1e-9)
    check_order(zipfile.ZipFile(r["paths"]["vsdx"]).read("visio/pages/page1.xml").decode())


def test_web_page_runs(tmp_path):
    import re
    pytest.importorskip("flask")
    from beamplan import web
    web.WORK_ROOT = str(tmp_path)
    c = web.app.test_client()
    ws = re.search(r'name="ws" value="([^"]+)"', c.get("/").text).group(1)
    data = dict(web.DEFAULTS, ws=ws, fwd_ranges="19.2-20.2", rtn_enabled="")
    data["fwd_gxt"] = (open(TX, "rb"), "tx.gxt")
    html = c.post("/run", data=data, content_type="multipart/form-data").text
    assert "Could not run" not in html and "Results" in html


def test_gateway_plan(tmp_path):
    import yaml
    from beamplan.cli import run_config
    cfg = yaml.safe_load(open(CFG))
    base = os.path.dirname(os.path.abspath(CFG))
    cfg["link_budget"]["templates"] = {}
    cfg["optimiser"] = {"iterations": 300, "restarts": 1, "seed": 1}
    for d in ("fwd", "rtn"):
        cfg[d]["gateways"] = []
    cfg["gateway"] = {"enabled": True, "band": "Ka", "pol_mode": "auto", "guard_mhz": 0, "n_spare": 1}
    r = run_config(cfg, base, str(tmp_path), quiet=True)
    gp = r["gateway"]
    # 8 TWTA blocks of 1100 MHz in 2.5 GHz: 2 per GW/pol -> 2 gateways dual pol, 4 single pol
    assert gp.n_active == 2 and gp.pol_mode_used == "dual"
    assert {o["mode"]: o["n_gw"] for o in gp.options} == {"dual": 2, "single": 4}
    for fp in gp.feeders.values():
        assert len(fp.placed) == 8
        for x in fp.placed:
            assert any(a - 1e-9 <= x.f_start_ghz and x.f_stop_ghz <= b + 1e-9 for a, b in fp.ranges)
        slots = {}
        for x in fp.placed:
            slots.setdefault((x.gw, x.pol), []).append((x.f_start_ghz, x.f_stop_ghz))
        for iv in slots.values():
            iv.sort()
            assert all(iv[k][1] <= iv[k + 1][0] + 1e-9 for k in range(len(iv) - 1))
    # Ka gateways share the user band: sites proposed outside the user contours, spare included
    assert gp.shares_user_band and len(gp.sites) == 3
    assert [s.role for s in gp.sites].count("spare") == 1
    assert all(s.edge_distance_km >= 100 for s in gp.sites)
    names = zipfile.ZipFile(r["paths"]["vsdx"]).namelist()
    assert "visio/pages/page2.xml" in names
    import openpyxl
    assert "GW_Plan" in openpyxl.load_workbook(r["paths"]["xlsx"]).sheetnames
    # too much bandwidth for the gateway band -> clear error
    cfg["gateway"]["uplink_ghz"] = "27.5-28.0"
    with pytest.raises(ValueError):
        run_config(cfg, base, str(tmp_path / "x"), quiet=True)
