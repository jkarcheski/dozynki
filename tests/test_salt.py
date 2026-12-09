"""SALT3 fits (brokers/salt.py, assemble.load_salt): what they are given, when the cached one is redone, and, when
sncosmo's SALT3 model and filters are already downloaded (data/sncosmo), that a fit recovers a simulated SN Ia.

Run with: .venv/bin/python -m pytest tests
"""

from pathlib import Path

import pytest

from dozynki import assemble, config, db, switches
from dozynki.brokers import salt

REPO_SNCOSMO = Path(__file__).resolve().parent.parent / "data" / "sncosmo"


def _det(mjd, band, flux, survey="lsst"):
    return {"survey": survey, "kind": "detection", "mjd": mjd, "band": band, "diff_flux": flux, "diff_flux_err": 10.0}


def _cached_object(oid, points):
    db.add_to_queue(oid, f"ANT_{oid}", 150.0, 2.0, "test", {})
    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 150.0, "dec": 2.0, "points": points})


def test_too_few_points_is_no_fit_and_never_runs_sncosmo(monkeypatch):
    monkeypatch.setattr(salt, "_sncosmo", lambda: pytest.fail("nothing to fit"))
    pts = [{"mjd": 1.0 + i, "band": "r", "flux": 5.0, "flux_err": 1.0, "detected": True} for i in range(3)]
    pts.append({"mjd": 9.0, "band": "swift_uvw1", "flux": 5.0, "flux_err": 1.0, "detected": True})
    out = salt.fit(pts)
    assert out["result"] is None and "3 points" in out["errors"]["points"]


def test_the_fit_is_cached_and_redone_when_the_light_curve_or_tns_redshift_changes(monkeypatch):
    calls = []
    monkeypatch.setattr(salt, "fit", lambda pts, z=None: (calls.append((len(pts), z)),
                                                         {"input": salt.signature(pts), "result": {"n": len(pts)}, "errors": {}})[1])
    oid = "1700000000000000101"
    _cached_object(oid, [_det(60000.0, "r", 100.0)])
    assert assemble.load_salt(oid, "tester")["fit"]["result"] == {"n": 1}
    assemble.load_salt(oid, "tester")
    assert calls == [(1, None)]
    assert assemble.salt_opinion(oid, "tester")["stale"] is False
    db.cache_put(oid, "tns", [{"name": "SN 2026abc", "type": "SN Ia", "redshift": 0.05, "sep": 0.3}])
    assert assemble.salt_opinion(oid, "tester")["stale"] is True  # TNS has a redshift now
    assemble.load_salt(oid, "tester")
    assert calls[-1] == (1, 0.05)
    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 150.0, "dec": 2.0,
                                  "points": [_det(60000.0, "r", 100.0), _det(60003.0, "g", 90.0)]})
    assemble.load_salt(oid, "tester")
    assert calls[-1] == (2, 0.05) and len(calls) == 3
    assert assemble.salt_opinion(oid, "other") is None  # per labeler
    assert switches.hide({"salt": db.cache_get(oid, "salt:tester")}, {"salt"})["salt"]["data"]["off"]


def test_salt_is_switched_off_with_the_fits():
    assert switches.SOURCES["salt"][0] == switches.SOURCES["seldon"][0] == "Fits"


@pytest.mark.skipif(not (REPO_SNCOSMO / "models").is_dir(), reason="sncosmo's SALT3 model isn't downloaded (data/sncosmo)")
def test_a_simulated_sn_ia_is_recovered(monkeypatch):
    np = pytest.importorskip("numpy")
    sncosmo = pytest.importorskip("sncosmo")
    monkeypatch.setattr(config, "DATA_DIR", REPO_SNCOSMO.parent)
    sncosmo.conf.data_dir = str(REPO_SNCOSMO)
    model = sncosmo.Model(source="salt3")
    model.set(z=0.08, t0=61000.0, x1=0.7, c=0.05)
    model.set_source_peakabsmag(-19.3, "bessellb", "ab")
    rng = np.random.default_rng(1)
    points = []
    for band in ("g", "r", "i"):
        for mjd in np.arange(60985.0, 61050.0, 3.0):
            flux = float(model.bandflux(f"lsst{band}", mjd, zp=salt.ZP, zpsys="ab"))
            err = 0.03 * abs(flux) + 200.0
            points.append({"mjd": float(mjd), "band": band, "flux": flux + rng.normal(0, err), "flux_err": err, "detected": True})
    out = salt.fit(points, redshift=0.08)
    r = out["result"]
    assert r, out["errors"]
    assert abs(r["params"]["t0"] - 61000.0) < 1.0 and abs(r["params"]["x1"] - 0.7) < 0.4 and abs(r["params"]["c"] - 0.05) < 0.05
    assert r["z_fixed"] and not r["at_bounds"] and r["chi2"] / r["ndof"] < 2 and set(r["curves"]) == {"g", "r", "i"}
    assert out["seconds"] < 10
