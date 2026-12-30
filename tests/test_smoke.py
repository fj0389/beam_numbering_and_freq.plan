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


def _synthetic_plot(path, beams, levels=(-3.0, -5.0), xlim=None, aspect="auto"):
    """A SatSoft-like lon/lat contour plot; returns pixel params (ax, bx, ay, by) of the truth."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 7), dpi=100)
    ax.set_facecolor("#CFE8FF")
    for b in beams:
        for c in b.contours:
            if c.level_db in levels:
                ax.plot(np.r_[c.lon, c.lon[:1]], np.r_[c.lat, c.lat[:1]],
                        color={-3.0: "#00A000", -5.0: "#0000FF"}.get(c.level_db, "#CC00CC"), lw=1.2)
        ax.text(b.lon0 + 1, b.lat0 + 1.2, "46.1", color="red", fontsize=7)
    ax.grid(color="#BBBBBB")
    ax.set_aspect(aspect)
    if xlim:
        ax.set_xlim(*xlim)
    fig.canvas.draw()
    H = fig.canvas.get_width_height()[1]
    p0, p1 = ax.transData.transform((40, 25)), ax.transData.transform((50, 35))
    axp = (p1[0] - p0[0]) / 10
    ayp = -(p1[1] - p0[1]) / 10
    truth = (axp, p0[0] - axp * 40, ayp, (H - p0[1]) - ayp * 25)
    fig.savefig(path)
    plt.close(fig)
    return truth


def test_numbering_rules():
    from beamplan.gxt import renumber
    g = parse_gxt(TX, "rows")
    lats = [b.lat0 for b in g.beams]
    assert lats[0] > lats[-1] and g.beams[0].lon0 < g.beams[1].lon0     # north first, west to east
    order = [b.gxt_id for b in parse_gxt(TX, "boresight").beams][::-1]
    g = parse_gxt(TX, "custom", order)
    assert [b.gxt_id for b in g.beams] == order
    with pytest.raises(ValueError):
        renumber(g.beams, "custom", order[:-1])


@pytest.mark.parametrize("xlim,aspect", [(None, "equal"), ((38, 58), "auto")])
def test_contour_image_auto(tmp_path, xlim, aspect):
    from beamplan.contour_image import number_image
    g = parse_gxt(TX, "rows")
    img = tmp_path / "plot.png"
    ax, bx, ay, by = _synthetic_plot(str(img), g.beams, xlim=xlim, aspect=aspect)
    r = number_image(str(img), g.beams, 46.0, str(tmp_path), "t", {})
    fit = r["fit"]
    assert fit.ok and fit.projection in ("lonlat", "mercator")
    for b in g.beams:                    # boresights land within 3 px of the truth
        if xlim and not (xlim[0] < b.lon0 < xlim[1]):
            continue
        from beamplan.contour_image import project, _to_px
        u, v = project(b.lon0, b.lat0, fit.projection, 46.0)
        x, y = _to_px(u, v, fit.params)
        assert abs(x - (ax * b.lon0 + bx)) < 3 and abs(y - (ay * b.lat0 + by)) < 3
    assert os.path.getsize(r["paths"]["numbered"]) > 0 and os.path.getsize(r["paths"]["check"]) > 0


def test_contour_image_manual_and_visio(tmp_path):
    import yaml
    from beamplan.cli import run_config
    g = parse_gxt(TX, "rows")
    img = tmp_path / "plot.png"
    ax, bx, ay, by = _synthetic_plot(str(img), g.beams, aspect="equal")
    refs = [[ax * lo + bx, ay * la + by, lo, la] for lo, la in ((36, 20), (60, 36))]
    cfg = yaml.safe_load(open(CFG))
    cfg["link_budget"]["templates"] = {}
    cfg["optimiser"] = {"iterations": 200, "restarts": 1, "seed": 1}
    cfg["beam_numbering"] = "snake"
    cfg["gateway"] = {"enabled": False}
    cfg["contour_image"] = {"path": str(img), "projection": "lonlat", "reference_points": refs}
    r = run_config(cfg, os.path.dirname(os.path.abspath(CFG)), str(tmp_path / "out"), quiet=True)
    assert r["image"]["fit"].method == "manual"
    z = zipfile.ZipFile(r["paths"]["vsdx"])
    names = z.namelist()
    assert "visio/media/image1.png" in names
    from beamplan.visio_out import check_order
    rels = [n for n in names if n.startswith("visio/pages/_rels/page") and n != "visio/pages/_rels/pages.xml.rels"]
    assert len(rels) == 1 and "relationships/image" in z.read(rels[0]).decode()
    xml = z.read(rels[0].replace("_rels/", "").replace(".rels", "")).decode()
    check_order(xml)
    assert "ForeignData" in xml


def _cfg_dirs(**dirs):
    d = lambda **k: {"polarizations": ["RHCP", "LHCP"], "twta_alignment": "auto", **k}  # noqa: E731
    cfg = {"project": "t", "gxt": {"fwd": os.path.abspath(TX), "rtn": os.path.abspath(GXT)},
           "analysis": {"coverage_level_db": -5, "ci_threshold_db": 20, "sidelobe_floor_db": None},
           "optimiser": {"iterations": 600, "restarts": 2, "seed": 1}, "output": {"basename": "t"}}
    cfg.update({k: d(**v) for k, v in dirs.items()})
    return cfg


def test_twta_counts_and_per_beam_bw(tmp_path):
    from beamplan.cli import run_config
    cfg = _cfg_dirs(
        fwd=dict(band_ghz="17.7-20.2", n_twta=8, twta_max_bw_mhz=1100, shared_spacing_mhz=100,
                 shared_bw_mode="user", shared_bw_mhz=[450], dedicated_bw_mhz=900,
                 dedicated_twtas=4, beams_per_shared_twta=2),
        rtn=dict(band_ghz="27.5-30.0", n_twta=8, twta_max_bw_mhz=1150, shared_spacing_mhz=20,
                 beams_per_shared_twta=6, shared_bw_mode="user", shared_bw_mhz=[125],
                 beam_bw_mhz="3=60, B7=200"))
    r = run_config(cfg, ".", str(tmp_path), quiet=True)
    fwd, rtn = r["plans"]["FWD"], r["plans"]["RTN"]
    assert sorted(len(t.beams) for t in fwd.twtas) == [1, 1, 1, 1, 2, 2, 2, 2]
    assert {a.bw_mhz for a in fwd.assignments if a.shared} == {450}       # one value for all
    assert {a.bw_mhz for a in fwd.assignments if not a.shared} == {900}
    assert [len(t.beams) for t in rtn.twtas] == [6, 6] and rtn.spare_twtas == 6
    bw = {a.beam: a.bw_mhz for a in rtn.assignments}
    assert bw[3] == 60 and bw[7] == 200 and bw[1] == 125
    for t in rtn.twtas:                                                    # channel fits the TWTA
        assert (t.f_stop_ghz - t.f_start_ghz) * 1000 <= 1150 + 1e-6
        assert 27.5 - 1e-9 <= t.f_start_ghz and t.f_stop_ghz <= 30.0 + 1e-9


def test_layout_errors(tmp_path):
    from beamplan.cli import run_config
    too_many = _cfg_dirs(fwd=dict(band_ghz="17.7-20.2", n_twta=8, twta_max_bw_mhz=1100,
                                  shared_spacing_mhz=100, dedicated_twtas=7, beams_per_shared_twta=2))
    with pytest.raises(ValueError, match="needs 10 TWTAs"):
        run_config(too_many, ".", str(tmp_path), quiet=True)
    no_fit = _cfg_dirs(fwd=dict(band_ghz="29.5-30.0", n_twta=2, twta_max_bw_mhz=1150,
                                shared_spacing_mhz=0, shared_bw_mode="user", shared_bw_mhz=[125]))
    with pytest.raises(ValueError, match="does not fit"):
        run_config(no_fit, ".", str(tmp_path), quiet=True)


def test_bandwidth_suggestions(tmp_path):
    from beamplan.cli import run_config
    from beamplan.planner import suggestions_as_input
    cfg = _cfg_dirs(fwd=dict(band_ghz="17.7-18.3", n_twta=4, twta_max_bw_mhz=600,
                             shared_spacing_mhz=0, beams_per_shared_twta=3))
    cfg["analysis"].update(ci_threshold_db=30, sidelobe_floor_db=-30)     # force co-channel conflicts
    plan = run_config(cfg, ".", str(tmp_path), quiet=True)["plans"]["FWD"]
    sugg = [s for s in plan.suggestions if s["new_bw_mhz"]]
    assert sugg
    for s in sugg:
        assert s["new_bw_mhz"] < s["bw_mhz"] and s["new_ci_db"] > s["ci_db"]
        assert s["start_ghz"] - 1e-9 <= s["new_start_ghz"] and s["new_stop_ghz"] <= s["stop_ghz"] + 1e-9
    assert "=" in suggestions_as_input(plan.suggestions)


def test_basemap_clip():
    from beamplan.basemap import countries
    polys = countries(34, 62, 15, 38)                     # Middle East box
    assert len(polys) > 10
    for p in polys:
        assert p[:, 0].min() >= 34 - 1e-6 and p[:, 0].max() <= 62 + 1e-6
