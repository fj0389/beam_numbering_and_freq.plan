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
