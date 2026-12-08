"""An object labeled before it alerted again: a night run screens it again on the new light curve, and if the filter
keeps it, it goes back to the queue of whoever labeled it (labels kept). Without newer alerts it stays vetted."""

import json

import pytest

from dozynki import db, nights, rejection, screen

LABELED_AT = "2026-11-01T00:00:00+00:00"
T = db._mjd(LABELED_AT)  # the label's time as MJD


def _labeled(oid, labeler="vetter", status="labeled", klass="transient"):
    db.add_label({"object_id": oid, "phase": "blind", "klass": klass, "labeler": labeler, "created_at": LABELED_AT})
    db.set_status(oid, labeler, status)


def _points(*mjds):
    return {"locus_id": "L", "ra": 1.0, "dec": 2.0, "points": [{"kind": "detection", "mjd": m, "survey": "lsst"} for m in mjds]}


def _row(oid, last_mjd, run):
    return (oid, "L", 1.0, 2.0, "antares_night_filtered", {"run": run, "screen": {"name": "f", "pipeline": [], "version": "v", "labeler": "vetter"}},
            {"last_mjd": last_mjd, "n_det": 3})


def test_labeled_before_finds_labels_older_than_the_newest_alert():
    _labeled("na-old")
    _labeled("na-new")
    _labeled("na-skip", status="skipped")
    _labeled("na-watch", status="watch")
    newest = {"na-old": T - 1, "na-new": T + 1, "na-skip": T + 1, "na-watch": T + 1, "na-unlabeled": T + 1}
    assert db.labeled_before(newest) == {"na-new", "na-watch"}  # a skipped object stays skipped


def test_a_held_object_with_newer_alerts_is_screened_again():
    db.add_many_screening([_row("na-held", T - 1, 1), _row("na-same", T - 1, 1)], "f")
    for oid in ("na-held", "na-same"):
        db.set_screened(oid, "pending", "kept")
    db.add_many_screening([_row("na-held", T + 2, 2), _row("na-same", T - 1, 2)], "f", rescreen={"na-held"})
    held, same = db.get_queue_item("na-held"), db.get_queue_item("na-same")
    assert (held["status"], held["last_mjd"]) == ("screening", T + 2)  # the listing's newer summary
    assert same["status"] == "pending"


def test_a_random_mode_object_is_left_alone():
    db.add_to_queue("na-rand", None, 1.0, 2.0, "antares_random_lsst", {})
    db.add_many_screening([_row("na-rand", T + 2, 1)], "f", rescreen={"na-rand"})
    assert db.get_queue_item("na-rand")["screen"] is None


def test_requeue_if_newer_only_for_labels_older_than_the_alert():
    _labeled("na-two", labeler="early")
    db.add_label({"object_id": "na-two", "phase": "blind", "klass": "transient", "labeler": "late",
                  "created_at": "2026-11-10T00:00:00+00:00"})
    db.set_status("na-two", "late", "labeled")
    assert db.requeue_if_newer("na-two", T + 2) == ["early"]
    statuses = {r["labeler"]: r["status"] for r in db.query("SELECT labeler, status FROM queue_status WHERE object_id = 'na-two'")}
    assert statuses == {"late": "labeled"}
    assert len(db.labels_for("na-two", "early")) == 1  # the label stays


@pytest.fixture
def screening(monkeypatch):
    """screen._screen_one with ANTARES returning a light curve that now reaches T + 2, and a pipeline that keeps
    everything unless keep is set False."""
    fetched = []
    state = {"keep": True}

    def fetch_antares(item):
        fetched.append(item["object_id"])
        return _points(T - 3, T + 2)

    monkeypatch.setattr(screen.assemble, "_fetch_antares", fetch_antares)
    monkeypatch.setattr(screen.details, "ensure", lambda *a, **k: None)
    monkeypatch.setattr(rejection, "features", lambda oid: {})
    monkeypatch.setattr(rejection, "apply", lambda feats, pipeline, label: {} if state["keep"] else {"gaia_star": 1})
    monkeypatch.setattr(rejection, "first_rejection", lambda d: next(iter(d), None))
    monkeypatch.setattr(db, "save_pipeline", lambda *a: None)
    monkeypatch.setattr(db, "save_rejections", lambda *a: None)
    return fetched, state


def _screen(oid):
    row = db.query("SELECT object_id, source_params FROM queue WHERE object_id = ?", (oid,))[0]
    screen._screen_one(row)


def test_kept_with_newer_alerts_goes_back_to_the_queue_on_a_fresh_light_curve(screening):
    fetched, _ = screening
    db.add_many_screening([_row("na-kept", T - 3, 1)], "f")
    db.cache_put("na-kept", "antares", _points(T - 3))  # what the vetter saw when labeling
    _labeled("na-kept")
    db.add_many_screening([_row("na-kept", T + 2, 2)], "f", rescreen={"na-kept"})
    _screen("na-kept")
    assert fetched == ["na-kept"]  # the cached light curve was stale, so it was fetched again
    assert db.get_queue_item("na-kept")["status"] == "pending"
    assert not db.query("SELECT 1 FROM queue_status WHERE object_id = 'na-kept'")  # back in the vetter's queue
    run = {"id": 1, "night": "2026-11-03", "screen": "f", "state": "done"}
    run_counts = _counts(["na-kept"], run)
    assert (run_counts["returned"], run_counts["vetted"], run_counts["done"]) == (1, 0, False)


def test_rejected_or_no_newer_alerts_stays_vetted(screening):
    fetched, state = screening
    db.add_many_screening([_row("na-rej", T + 2, 1), _row("na-cur", T - 3, 1)], "f")
    db.cache_put("na-cur", "antares", _points(T - 3))
    _labeled("na-rej")
    _labeled("na-cur", klass="star")
    state["keep"] = False
    _screen("na-rej")
    state["keep"] = True
    _screen("na-cur")
    assert fetched == ["na-rej"]  # na-cur's cache already reaches its newest alert
    assert {r["object_id"] for r in db.query("SELECT object_id FROM queue_status WHERE status = 'labeled' "
                                             "AND object_id IN ('na-rej', 'na-cur')")} == {"na-rej", "na-cur"}


def _counts(ids, run, labeler="vetter"):
    db.execute("INSERT OR REPLACE INTO night_runs (id, night, screen, version, pipeline, seed, state, object_ids, started_at) "
               "VALUES (?, ?, ?, 'v', '[]', 0, ?, ?, ?)", (run["id"], run["night"], run["screen"], run["state"], json.dumps(ids), db.now()))
    return next(r for r in nights.night_runs(labeler, "f") if r["id"] == run["id"])
