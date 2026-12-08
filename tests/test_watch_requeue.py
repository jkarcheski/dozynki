"""The watchlist's "Back to queue": one watched object back in your vetter queue, still on your watchlist until it is
labeled again without "watch"."""

import json

from fastapi.testclient import TestClient

from dozynki import db
from dozynki.app import LABELER, app


def _watched(oid, labeler=LABELER):
    db.add_to_queue(oid, None, 150.0, 2.0, "test", {})
    db.add_label({"object_id": oid, "phase": "blind", "klass": "transient", "flags": json.dumps(["watch"]),
                  "labeler": labeler, "created_at": db.now()})
    db.set_status(oid, labeler, "watch")


def _on_watchlist(oid):
    return oid in {r["object_id"] for r in db.watchlist(LABELER)}


def _queued(oid):
    return oid in {r["object_id"] for r in db.next_pending(LABELER, -1)}


def test_back_to_queue_keeps_it_on_the_watchlist_and_keeps_its_labels():
    _watched("requeue-1")
    assert _on_watchlist("requeue-1") and not _queued("requeue-1")
    r = TestClient(app).post("/api/watch/requeue/requeue-1")
    assert r.status_code == 200
    assert _on_watchlist("requeue-1") and _queued("requeue-1")
    assert next(r for r in db.watchlist(LABELER) if r["object_id"] == "requeue-1")["in_queue"]
    assert db.labels_for("requeue-1", LABELER)
    assert TestClient(app).post("/api/watch/requeue/requeue-1").status_code == 404  # already in the queue


def test_labeling_it_again_without_watch_takes_it_off_the_watchlist():
    _watched("requeue-4")
    db.set_status("requeue-4", LABELER, None)  # back in the queue (by hand, a recheck or newer alerts)
    db.add_label({"object_id": "requeue-4", "phase": "followup", "klass": "transient", "flags": "[]",
                  "labeler": LABELER, "created_at": db.now()})
    db.set_status("requeue-4", LABELER, "labeled")
    assert not _on_watchlist("requeue-4")


def test_newer_alerts_put_it_back_in_the_queue_and_keep_it_on_the_watchlist():
    _watched("requeue-5")
    assert db.requeue_if_newer("requeue-5", db._mjd(db.now()) + 1) == [LABELER]
    assert _on_watchlist("requeue-5") and _queued("requeue-5")


def test_only_an_object_on_your_watchlist_can_be_put_back():
    _watched("requeue-2", labeler="someone else")
    db.add_to_queue("requeue-3", None, 150.0, 2.0, "test", {})
    db.set_status("requeue-3", LABELER, "skipped")
    client = TestClient(app)
    assert client.post("/api/watch/requeue/requeue-2").status_code == 404
    assert client.post("/api/watch/requeue/requeue-3").status_code == 404
    assert client.post("/api/watch/requeue/nope").status_code == 404
    assert not _queued("requeue-3")  # a skipped object stays skipped


def test_a_watched_object_a_filter_threw_out_or_that_was_cleared_can_come_back():
    _watched("requeue-6")
    db.set_status("requeue-6", LABELER, "cleared")
    db.execute("UPDATE queue SET status = 'filtered', screen_result = 'gaia_star' WHERE object_id = 'requeue-6'")
    row = next(r for r in db.watchlist(LABELER) if r["object_id"] == "requeue-6")
    assert not row["in_queue"]
    assert TestClient(app).post("/api/watch/requeue/requeue-6").status_code == 200
    assert _queued("requeue-6") and _on_watchlist("requeue-6")
    assert db.get_queue_item("requeue-6")["screen_result"] == "gaia_star"
