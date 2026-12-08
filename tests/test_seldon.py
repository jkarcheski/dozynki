"""SELDON: the light curve it is given, the worker it runs in, and when its cached result is redone
(brokers/seldon.py, assemble._seldon). The worker is a stand-in script, so no SELDON environment is needed.

Run with: .venv/bin/python -m pytest tests
"""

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


def test_fetch_without_seldon_configured_or_for_a_ztf_object(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", False)
    assert seldon.fetch(OID, [_det(60000.0, "r", 1.0)], []) == {"enabled": False}
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    out = seldon.fetch(None, [_det(60000.0, "r", 1.0)], [])
    assert out["result"] is None and out["errors"] == {"lsst": "LSST objects only"}
    assert seldon.fetch(OID, [], [])["errors"] == {"lsst": "no LSST photometry"}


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
    out = seldon.fetch(OID, [_det(60000.0, "r", 1.0), _det(60001.0, "g", 2.0)], [])
    assert out["errors"] == {} and out["result"] == {"n": 2, "args": [str(tmp_path / "w.ckpt"), str(tmp_path / "hparams.yaml")]}
    proc = w.proc
    assert seldon.fetch(OID, [_det(60000.0, "r", 1.0)], [])["result"]["n"] == 1
    assert w.proc is proc  # the model stays loaded


def test_a_worker_that_dies_is_replaced_on_the_next_request(worker):
    w, _ = worker
    assert "stopped" in seldon.fetch(OID, [_det(60000.0, "y", 1.0)], [])["errors"]["model"]
    assert w.proc is None
    assert seldon.fetch(OID, [_det(60000.0, "r", 1.0)], [])["result"]["n"] == 1


def test_a_worker_that_cannot_load_is_not_restarted_on_every_object(worker, monkeypatch):
    w, tmp_path = worker
    monkeypatch.setattr(config, "SELDON_WEIGHTS", str(tmp_path / "broken.ckpt"))
    starts = []
    real_start = w._start
    monkeypatch.setattr(w, "_start", lambda: (starts.append(1), real_start()))
    for _ in range(2):
        assert "bad weights" in seldon.fetch(OID, [_det(60000.0, "r", 1.0)], [])["errors"]["model"]
    assert w.proc is None and w.failed


def test_cached_result_is_redone_only_when_its_light_curve_changes(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", True)
    oid = "1700000000000000001"
    calls = []
    monkeypatch.setattr(seldon, "fetch", lambda lsst_id, pts, forced: (
        calls.append(len(seldon.light_curve(pts, forced))),
        {"enabled": True, "input": seldon.signature(seldon.light_curve(pts, forced)), "result": {"n": 1}, "errors": {}})[1])
    ant = {"points": [_det(60000.0, "r", 1.0)]}
    assemble._seldon(oid, ant)
    assemble._seldon(oid, ant)
    assert calls == [1]
    db.cache_put(oid, "babamul", {"enabled": True, "forced_phot": [_forced(59990.0, "r", 0.5)]})
    assemble._seldon(oid, ant)  # Babamul's forced photometry arrived
    ant["points"].append(_det(60003.0, "g", 4.0))
    assemble._seldon(oid, ant)  # a new alert
    assemble._seldon(oid, ant)
    assert calls == [1, 2, 3]
    assemble._seldon(oid, ant, refresh=True)
    assert len(calls) == 4


def test_without_seldon_configured_nothing_is_run(monkeypatch):
    monkeypatch.setattr(config, "SELDON_ENABLED", False)
    monkeypatch.setattr(seldon, "fetch", lambda *a: pytest.fail("SELDON isn't configured"))
    oid = "1700000000000000002"
    assert assemble._seldon(oid, {"points": []})["data"] == {"enabled": False}
    assert assemble._seldon(oid, {"points": []})["data"] == {"enabled": False}
