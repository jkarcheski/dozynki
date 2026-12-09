"""SELDON: the light curve it is given, the worker it runs in, and when its cached result is redone
(brokers/seldon.py, assemble._seldon). The worker is a stand-in script, so no SELDON environment is needed.

Run with: .venv/bin/python -m pytest tests
"""

import json
import sys
import textwrap

import pytest

from dozynki import assemble, config, db
from dozynki.brokers import seldon

OID = "170587117208469530"


def _det(mjd, band, flux, survey="lsst"):
    return {"survey": survey, "kind": "detection", "mjd": mjd, "band": band, "diff_flux": flux, "diff_flux_err": 10.0}


def _forced(mjd, band, flux):
    return {"survey": "lsst", "kind": "forced", "mjd": mjd, "band": band, "diff_flux": flux, "diff_flux_err": 12.0}


def test_light_curve_is_lsst_detections_and_forced_points_at_other_epochs():
    ant = [_det(60010.0, "r", 500.0), _det(60005.0, "g", 300.0), _det(60011.0, "r", 600.0, survey="ztf"),
           _det(60012.0, "i", None), {"survey": "ztf", "kind": "upper_limit", "mjd": 60001.0, "band": "g"}]
    forced = [_forced(60010.0004, "r", 480.0),  # the r detection's epoch: the detection is kept
              _forced(60010.0004, "g", 20.0),  # same time, other band: kept
              _forced(60001.0, "g", -3.0), _forced(60002.0, "r", None)]
    points = seldon.light_curve(ant, forced)
    assert [(p["mjd"], p["band"], p["detected"]) for p in points] == [
        (60001.0, "g", False), (60005.0, "g", True), (60010.0, "r", True), (60010.0004, "g", False)]
    assert seldon.signature(points) == {"n": 4, "last_mjd": 60010.0004}


def _yse(mjd, telescope, instrument, band, mag, mag_err=0.1):
    return {"mjd": mjd, "telescope": telescope, "instrument": instrument, "band": band, "mag": mag, "mag_err": mag_err}


def test_yse_pz_points_are_named_by_their_filter():
    assert seldon.yse_band(_yse(1, "P48", "ZTF-Cam", "r-ZTF", 19)) == "ztf_r"
    assert seldon.yse_band(_yse(1, "P48", "ZTF-Cam", "g", 19)) == "ztf_g"
    assert seldon.yse_band(_yse(1, "ATLAS", "HKO", "orange-ATLAS", 19)) == "atlas_o"
    assert seldon.yse_band(_yse(1, "ATLAS", "ATLAS", "c", 19)) == "atlas_c"
    assert seldon.yse_band(_yse(1, "Pan-STARRS2", "GPC2", "w", 19)) == "ps1_w"
    assert seldon.yse_band(_yse(1, "Blanco", "DECam", "Y", 19)) == "decam_y"
    assert seldon.yse_band(_yse(1, "Rubin_Observatory_/_Simonyi_Survey_Telescope", "LSSTCam", "i-LSST", 19)) == "i"
    assert seldon.yse_band(_yse(1, "P48", "ZTF-Cam", "Unknown", 19)) is None
    assert seldon.yse_band(_yse(1, "Swift", "UVOT", "UVW1", 19)) is None


def test_each_source_has_its_own_light_curve_and_all_of_them_one_together():
    ant = [_det(60010.0, "r", 500.0), _det(60011.0, "g", 800.0, survey="ztf")]
    babamul = {"forced_phot": [_forced(60001.0, "g", 5.0)],
               "ztf_match": {"forced_phot": [{**_forced(60003.0, "r", 7.0), "survey": "ztf"}]}}
    yse = [_yse(60011.0002, "P48", "ZTF-Cam", "g-ZTF", 23.9),  # ANTARES's ZTF g point again
           _yse(60011.0002, "P48", "ZTF-Cam", "g", 23.9),  # and once more, under another band name
           _yse(60012.0, "ATLAS", "HKO", "orange-ATLAS", 19.0),
           _yse(60013.0, "ATLAS", "HKO", "orange-ATLAS", 19.5, mag_err=3.0)]  # a non-detection
    curves = seldon.light_curves(ant, babamul, yse)
    bands = {k: [(p["mjd"], p["band"]) for p in v] for k, v in curves.items()}
    assert bands["lsst"] == [(60001.0, "g"), (60010.0, "r")]
    assert bands["ztf"] == [(60003.0, "ztf_r"), (60011.0, "ztf_g")]
    assert bands["yse"] == [(60011.0002, "ztf_g"), (60012.0, "atlas_o")]
    assert bands["all"] == [(60001.0, "g"), (60003.0, "ztf_r"), (60010.0, "r"), (60011.0, "ztf_g"), (60012.0, "atlas_o")]
    o = curves["yse"][1]
    assert o["flux"] == pytest.approx(10 ** (-0.4 * (19.0 - 31.4))) and o["flux_err"] == pytest.approx(o["flux"] * 0.1 / 1.0857)


def test_a_fit_without_points_is_not_run(monkeypatch):
    monkeypatch.setattr(seldon._worker, "run", lambda request: pytest.fail("nothing to fit"))
    assert seldon.fit([]) == {"input": {"n": 0, "last_mjd": None}, "result": None, "errors": {"points": "no photometry"}}


def test_hparams_found_beside_the_weights_or_in_the_run_directory(tmp_path):
    run = tmp_path / "run"
    (run / "checkpoints").mkdir(parents=True)
    weights = run / "checkpoints" / "epoch=1.ckpt"
    assert seldon.hparams_path(weights, explicit="") is None
    (run / "hparams.yaml").write_text("")
    assert seldon.hparams_path(weights, explicit="") == run / "hparams.yaml"
    (run / "checkpoints" / "hparams.yaml").write_text("")
    assert seldon.hparams_path(weights, explicit="") == run / "checkpoints" / "hparams.yaml"
    assert seldon.hparams_path(weights, explicit="/x/h.yaml").as_posix() == "/x/h.yaml"


FAKE_WORKER = """
    import json, sys
    print("noise on stderr", file=sys.stderr)
    if sys.argv[1].endswith("broken.ckpt"):
        print(json.dumps({"ok": False, "error": "loading SELDON: bad weights"}), flush=True)
        sys.exit()
    print(json.dumps({"ok": True, "ready": True}), flush=True)
    for line in sys.stdin:
        req = json.loads(line)
        if req["points"][0]["band"] == "y":
            sys.exit()  # dies mid-request
        print(json.dumps({"ok": True, "result": {"n": len(req["points"]), "args": sys.argv[1:]}}), flush=True)
"""


@pytest.fixture
def worker(monkeypatch, tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(textwrap.dedent(FAKE_WORKER))
    (tmp_path / "hparams.yaml").write_text("")
    monkeypatch.setattr(seldon, "WORKER", script)
    monkeypatch.setattr(config, "SELDON_PYTHON", sys.executable)
    monkeypatch.setattr(config, "SELDON_WEIGHTS", str(tmp_path / "w.ckpt"))
    monkeypatch.setattr(config, "SELDON_CONFIG", "")
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    w = seldon._Worker()
    monkeypatch.setattr(seldon, "_worker", w)
    yield w, tmp_path
    w._stop()


def test_the_worker_starts_once_and_answers_each_request(worker):
    w, tmp_path = worker
    out = seldon.fit(seldon.light_curve([_det(60000.0, "r", 1.0), _det(60001.0, "g", 2.0)], []))
    assert out["errors"] == {} and out["result"] == {
        "n": 2, "args": [str(tmp_path / "w.ckpt"), str(tmp_path / "hparams.yaml"), str(seldon.FILTER_DIR)]}
    proc = w.proc
    assert seldon.fit(seldon.light_curve([_det(60000.0, "r", 1.0)], []))["result"]["n"] == 1
    assert w.proc is proc  # the model stays loaded


def test_a_worker_that_dies_is_replaced_on_the_next_request(worker):
    w, _ = worker
    assert "stopped" in seldon.fit(seldon.light_curve([_det(60000.0, "y", 1.0)], []))["errors"]["model"]
    assert w.proc is None
    assert seldon.fit(seldon.light_curve([_det(60000.0, "r", 1.0)], []))["result"]["n"] == 1


def test_a_worker_that_cannot_load_is_not_restarted_on_every_object(worker, monkeypatch):
    w, tmp_path = worker
    monkeypatch.setattr(config, "SELDON_WEIGHTS", str(tmp_path / "broken.ckpt"))
    starts = []
    real_start = w._start
    monkeypatch.setattr(w, "_start", lambda: (starts.append(1), real_start()))
    for _ in range(2):
        assert "bad weights" in seldon.fit(seldon.light_curve([_det(60000.0, "r", 1.0)], []))["errors"]["model"]
    assert w.proc is None and w.failed


def _fake_fit(monkeypatch):
    calls = []
    monkeypatch.setattr(seldon, "fit", lambda pts: (
        calls.append([p["band"] for p in pts]),
        {"input": seldon.signature(pts), "result": {"n": len(pts)}, "errors": {}})[1])
    return calls


def _cached_object(oid, points):
    db.add_to_queue(oid, f"ANT_{oid}", 150.0, 2.0, "test", {})
    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 150.0, "dec": 2.0, "points": points})


def test_each_fit_is_redone_only_when_its_own_light_curve_changes(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    calls = _fake_fit(monkeypatch)
    oid = "1700000000000000001"
    _cached_object(oid, [_det(60000.0, "r", 1.0)])
    out = assemble.load_seldon(oid, "tester")
    assert sorted(out["fits"]) == ["all", "lsst", "yse", "ztf"] and len(calls) == 4  # every source, even empty
    assemble.load_seldon(oid, "tester")
    assert len(calls) == 4
    db.cache_put(oid, "babamul", {"enabled": True, "forced_phot": [_forced(59990.0, "r", 0.5)]})
    assemble.load_seldon(oid, "tester")  # Babamul's LSST forced photometry arrived: LSST and all again
    assert calls[4:] == [["r", "r"], ["r", "r"]]
    db.cache_put(oid, "yse:tester", {"enabled": True, "found": True, "photometry": [_yse(60005.0, "ATLAS", "ATLAS", "o", 18.0)]})
    assemble.load_seldon(oid, "tester")  # the labeler's YSE PZ photometry: YSE PZ and all again
    assert calls[6:] == [["atlas_o"], ["r", "r", "atlas_o"]]
    assemble.load_seldon(oid, "tester", refresh=True)
    assert len(calls) == 12
    assert assemble.seldon_opinion(oid, "other")  is None  # cached per labeler: their own YSE PZ login
    assert not any(f["stale"] for f in assemble.seldon_opinion(oid, "tester")["fits"].values())


def test_without_seldon_configured_nothing_is_run(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", False)
    monkeypatch.setattr(seldon, "fit", lambda *a: pytest.fail("SELDON isn't configured"))
    oid = "1700000000000000002"
    _cached_object(oid, [_det(60000.0, "r", 1.0)])
    assert assemble.load_seldon(oid, "tester") == {"enabled": False}


def test_opening_an_object_never_runs_seldon(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    monkeypatch.setattr(seldon, "fit", lambda *a: pytest.fail("SELDON runs only when the vetter asks"))
    oid = "1700000000000000003"
    _cached_object(oid, [_det(60000.0, "r", 1.0)])
    for kind, data in {"alerce": {"errors": {}}, "fink": {"errors": {}}, "babamul": {"enabled": False},
                       "xmatch": {"errors": {}, "host_candidates": []}}.items():
        db.cache_put(oid, kind, data)
    raw = assemble.with_profile(oid, assemble.load(oid), "tester")
    assert raw["seldon"] is None and assemble.opinions(raw)["seldon"] is None
    assert "SELDON" not in assemble.quick(oid, "tester")[1]


def test_the_fit_button_runs_seldon_after_the_blind_label_and_says_when_a_fit_is_stale(monkeypatch):
    from fastapi.testclient import TestClient
    from dozynki import app as app_module

    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    calls = _fake_fit(monkeypatch)
    oid = "1700000000000000005"
    points = [_det(60000.0, "r", 1.0)]
    _cached_object(oid, points)
    client = TestClient(app_module.app)

    monkeypatch.setattr(app_module, "_who", lambda request: "tester")
    monkeypatch.setattr(app_module, "_blind", lambda request: True)
    monkeypatch.setattr(app_module, "_has_blind_label", lambda object_id, who: False)
    assert client.post(f"/api/object/{oid}/seldon").status_code == 403 and calls == []

    monkeypatch.setattr(app_module, "_has_blind_label", lambda object_id, who: True)
    out = client.post(f"/api/object/{oid}/seldon").json()
    assert out["fits"]["lsst"]["result"] == {"n": 1} and out["sources"]["all"] == "All together"
    assert not any(f["stale"] for f in out["fits"].values()) and len(calls) == 4
    client.post(f"/api/object/{oid}/seldon")
    assert len(calls) == 4  # cached

    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 150.0, "dec": 2.0,
                                  "points": points + [_det(60002.0, "g", 3.0, survey="ztf")]})  # a ZTF alert
    stale = assemble.seldon_opinion(oid, "tester")["fits"]
    assert {k for k, f in stale.items() if f["stale"]} == {"ztf", "all"}
    out = client.post(f"/api/object/{oid}/seldon").json()
    assert not any(f["stale"] for f in out["fits"].values()) and calls[4:] == [["ztf_g"], ["r", "ztf_g"]]


def test_a_fit_made_before_fits_had_bands_is_redone(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    oid = "1700000000000000006"
    _cached_object(oid, [_det(60000.0, "r", 1.0)])
    old_curve = {"mjd": [60000.0], "flux": [1.0]}
    monkeypatch.setattr(seldon, "fit", lambda pts: {"input": seldon.signature(pts), "errors": {},
                                                   "result": {"curves": {"r": old_curve}} if pts else None})
    assemble.load_seldon(oid, "tester")
    assert assemble.seldon_opinion(oid, "tester")["fits"]["lsst"]["stale"] is True
    calls = _fake_fit(monkeypatch)
    assemble.load_seldon(oid, "tester")
    assert len(calls) == 2  # LSST and all together had a curve without a band; ZTF and YSE PZ had none


def _yse_flux(mjd, telescope, instrument, band, fluxcal, fluxcal_err, mag=None, mag_err=None):
    return {"mjd": mjd, "telescope": telescope, "instrument": instrument, "band": band, "fluxcal": fluxcal,
            "fluxcal_err": fluxcal_err, "mag": mag, "mag_err": mag_err}


def test_yse_pz_forced_fluxes_are_used_where_its_fluxcal_checks_out_and_its_lsst_copies_are_not():
    from dozynki.brokers import yse
    photometry = [
        _yse_flux(60900.0, "Blanco", "DECam", "g", 100.0, 10.0, mag=22.5, mag_err=0.1),  # FLUXCAL 100 is mag 22.5
        _yse_flux(60890.0, "Blanco", "DECam", "g", -6.0, 11.0),  # a non-detection: a forced flux, no magnitude
        _yse_flux(60901.0, "ATLAS", "HKO", "orange-ATLAS", 100.0, 10.0, mag=15.3, mag_err=0.1),  # FLUXCAL off its ZP
        _yse_flux(60899.0, "ATLAS", "HKO", "orange-ATLAS", 5.0, 9.0),
        _yse_flux(60010.0002, "P48", "ZTF-Cam", "r-ZTF", 35.7, 3.0, mag=23.618, mag_err=0.17),  # ANTARES's LSST r
    ]
    lsst = [{**_det(60010.0, "r", 1296.0), "mag": 23.6182}]
    out = yse.with_fluxes(photometry, lsst)
    assert out[0]["diff_flux"] == pytest.approx(100.0 * 10 ** (0.4 * 3.9)) and out[1]["diff_flux"] == pytest.approx(-6.0 * 10 ** (0.4 * 3.9))
    assert "diff_flux" not in out[2] and "diff_flux" not in out[3]
    assert out[4].get("lsst_copy") and not any(p.get("lsst_copy") for p in out[:4])
    points = seldon.yse_light_curve(photometry, lsst)
    assert [(p["mjd"], p["band"], p["detected"]) for p in points] == [
        (60890.0, "decam_g", False), (60900.0, "decam_g", True), (60901.0, "atlas_o", True)]


def test_a_fit_made_from_nightly_means_is_redone_with_every_point():
    from dozynki import assemble
    points = [_det(60000.0 + k, "r", 100.0) for k in range(3)]
    curve = {"mjd": [60000.0], "flux": [1.0], "lo": [0.5], "hi": [1.5]}
    fit = lambda **extra: {"input": seldon.signature(points), "result": {"n_given": 3, "curves": {"r": curve}, **extra}}
    assert not assemble._seldon_outdated(fit(), points)
    assert assemble._seldon_outdated(fit(reduced="nightly means"), points)


def test_a_fit_can_be_limited_to_a_time_range_which_stays_until_the_whole_light_curve_is_asked_for(monkeypatch):
    from fastapi.testclient import TestClient
    from dozynki import app as app_module

    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    monkeypatch.setattr(app_module, "_who", lambda request: "tester")
    monkeypatch.setattr(app_module, "_blind", lambda request: False)
    calls = _fake_fit(monkeypatch)
    oid = "1700000000000000007"
    # an early detection the labeler doesn't trust, then the main peak
    _cached_object(oid, [_det(60000.0, "g", 5.0)] + [_det(60300.0 + k, "r", 100.0) for k in range(3)])
    client = TestClient(app_module.app)
    assert client.post(f"/api/object/{oid}/seldon?window=60300,60400").json()["window"] == [60300.0, 60400.0]
    assert calls[:2] == [["r", "r", "r"], []]  # LSST, then ZTF: only the peak
    out = client.post(f"/api/object/{oid}/seldon").json()  # the cached fits, of that range, not stale
    assert out["window"] == [60300.0, 60400.0] and len(calls) == 4 and not any(f["stale"] for f in out["fits"].values())
    assert client.post(f"/api/object/{oid}/seldon?window=all").json()["window"] is None
    assert calls[4] == ["g", "r", "r", "r"]
    assert client.post(f"/api/object/{oid}/seldon?window=60400,60300").status_code == 400
    assert client.post(f"/api/object/{oid}/seldon?window=peak").status_code == 400


def test_a_fit_is_graded_by_how_well_its_curve_goes_through_the_detections():
    curve = {"mjd": [0.0, 10.0], "flux": [100.0, 100.0], "lo": [90.0, 90.0], "hi": [110.0, 110.0]}
    pt = lambda mjd, flux, det=True: {"mjd": mjd, "band": "r", "flux": flux, "flux_err": 10.0, "detected": det}
    good = seldon.fit_quality([pt(1, 105), pt(2, 95), pt(3, 112), pt(4, 0, False)], {"curves": {"r": curve}})
    assert good["n_det"] == 3 and good["med_abs_r_det"] == 0.5 and good["within3_det"] == 1.0
    assert good["in_band_det"] == pytest.approx(2 / 3, abs=1e-3) and good["within3"] == 0.75  # the forced point is 10σ off
    assert seldon.fit_grade(good) == "good"
    poor = seldon.fit_quality([pt(1, 400), pt(2, 500), pt(3, 100)], {"curves": {"r": curve}})
    assert poor["med_abs_r_det"] == 30.0 and seldon.fit_grade(poor) == "poor"
    assert seldon.fit_grade(seldon.fit_quality([pt(1, 140)], {"curves": {"r": curve}})) == "fair"
    assert seldon.fit_quality([pt(1, 1)], {"curves": {"g": curve}}) is None and seldon.fit_grade(None) is None


def test_an_old_fit_whose_reduced_field_is_empty_is_not_stale(monkeypatch):
    pts = [{"mjd": 1.0, "band": "r", "flux": 1.0, "flux_err": 1.0, "detected": True}]
    fit = {"input": seldon.signature(pts), "result": {"n_given": 1, "reduced": None, "curves": {"r": {"lo": [], "mjd": []}}}}
    assert not assemble._seldon_outdated(fit, pts)
    fit["result"]["reduced"] = "nightly means"
    assert assemble._seldon_outdated(fit, pts)
