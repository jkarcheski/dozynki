"""A label is saved at once, on the sources that had arrived; the rest are added to its record afterwards, marked late."""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from dozynki import app as appmod
from dozynki import assemble, db, tns
from dozynki.app import LABELER, app

KINDS = ("alerce", "fink", "babamul", "roman", "pittgoogle", "xmatch", "euclid", "gaia_dr4")


def _object(oid, missing=()):
    db.add_to_queue(oid, "ANT-x", 150.0, 2.0, "test", {})
    db.cache_put(oid, "antares", {"locus_id": "ANT-x", "ra": 150.0, "dec": 2.0, "survey": {}, "ztf_object_id": None, "tags": [],
                                  "catalogs": [], "catalog_matches": [], "num_alerts": 1, "lsst_details": {}, "thumbs": {},
                                  "points": [{"survey": "lsst", "kind": "detection", "mjd": 61000.0, "band": "r", "alert_id": "lsst:1",
                                              "ra": 150.0, "dec": 2.0, "diff_flux": 1000.0, "diff_flux_err": 50.0, "mag": 21.0}]})
    for kind in KINDS:
        if kind not in missing:
            db.cache_put(oid, kind, {"errors": {}, "host_candidates": []} if kind == "xmatch" else {})


@pytest.fixture
def slow(monkeypatch):
    """load() blocks until released, then Euclid is in; no slimming, TNS or archival search."""
    release, slimmed = threading.Event(), threading.Event()

    def load(oid, refresh=False, off=frozenset()):
        release.wait(10)
        if db.cache_get(oid, "euclid") is None:
            db.cache_put(oid, "euclid", {"covered": False})
        return assemble._gather(oid)
    monkeypatch.setattr(assemble, "load", load)
    monkeypatch.setattr(assemble, "slim_in_background", lambda *a, **k: slimmed.set())
    monkeypatch.setattr(appmod, "SLIM_AFTER", 0)
    monkeypatch.setattr(tns, "tns_for", lambda *a: [])
    yield release, slimmed
    release.set()


def _snapshot(oid):
    return json.loads(db.labels_for(oid, LABELER)[-1]["snapshot"])


def test_a_label_does_not_wait_and_marks_what_came_late(slow):
    release, slimmed = slow
    _object("once-late", missing=("euclid",))
    t = time.perf_counter()
    r = TestClient(app).post("/api/label", json={"object_id": "once-late", "klass": "star"})
    assert r.status_code == 200 and time.perf_counter() - t < 2
    before = _snapshot("once-late")
    assert before["late"] == ["euclid"] and before["fetched_at"]["euclid"] is None  # says so even if we stop here
    assert before["n_lsst_det"] == 1
    release.set()
    assert slimmed.wait(5)
    after = _snapshot("once-late")
    assert after["late"] == ["euclid"] and after["fetched_at"]["euclid"]
    assert after["fetched_at"] | {"euclid": None} == before["fetched_at"]
    assert {k: v for k, v in after.items() if k != "fetched_at"} == {k: v for k, v in before.items() if k != "fetched_at"}


def test_nothing_is_late_when_everything_had_arrived(slow):
    slow[0].set()
    _object("once-ready")
    TestClient(app).post("/api/label", json={"object_id": "once-ready", "klass": "star"})
    assert _snapshot("once-ready")["late"] == []


def test_a_source_that_fails_leaves_the_label_and_still_slims(slow, monkeypatch):
    _object("once-fail", missing=("euclid",))

    def fails(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(assemble, "load", fails)
    assert TestClient(app).post("/api/label", json={"object_id": "once-fail", "klass": "star"}).status_code == 200
    assert slow[1].wait(5)
    snap = _snapshot("once-fail")
    assert snap["late"] == ["euclid"] and snap["fetched_at"]["euclid"] is None


def test_the_needle_is_found_after_saving(slow, monkeypatch):
    monkeypatch.setattr(appmod.needle, "needle", lambda xm, matches: {"name": "SN 2026abc", "type": "SN Ia"})
    _object("once-needle", missing=("euclid",))
    c = TestClient(app)
    r = c.post("/api/label", json={"object_id": "once-needle", "klass": "transient"}).json()
    assert r["needle_pending"]
    url = f"/api/label/{r['id']}/needle"
    assert c.get(url).json() == {"done": False, "needle": None}
    slow[0].set()
    assert slow[1].wait(5)
    assert c.get(url).json() == {"done": True, "needle": {"name": "SN 2026abc", "type": "SN Ia"}}
    assert c.get(url).status_code == 404  # told once
    again = c.post("/api/label", json={"object_id": "once-needle", "klass": "transient"}).json()
    assert not again["needle_pending"]
