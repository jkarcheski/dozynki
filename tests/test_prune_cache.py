"""db.prune_cache: old cached fetches go for objects nobody needs, while labeled, listed, watched,
random-sample and example objects, and anything fetched recently, keep theirs.

Run with: .venv/bin/python -m pytest tests
"""

from datetime import datetime, timedelta, timezone

from dozynki import db


def _cached(oid, source="antares_night_filtered", age_days=5):
    db.add_to_queue(oid, None, 1.0, 2.0, source, {})
    db.cache_put(oid, "antares", {"points": [1, 2, 3]})
    old = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat(timespec="seconds")
    db.execute("UPDATE cache SET fetched_at = ? WHERE object_id = ?", (old, oid))


def _has_cache(oid):
    return bool(db.query("SELECT 1 FROM cache WHERE object_id = ?", (oid,)))


def test_old_unneeded_cache_goes():
    _cached("pr_old")
    db.prune_cache(4)
    assert not _has_cache("pr_old")
    assert db.get_queue_item("pr_old")  # the queue row stays


def test_recent_cache_stays():
    _cached("pr_new", age_days=1)
    db.prune_cache(4)
    assert _has_cache("pr_new")


def test_needed_objects_keep_their_cache():
    _cached("pr_lab")
    db.add_label({"object_id": "pr_lab", "phase": "blind", "klass": "SN", "created_at": db.now()})
    _cached("pr_list")
    db.execute("INSERT INTO list_members (list, object_id, entry, kind, added_at) "
               "VALUES ('mine', 'pr_list', 'pr_list', 'dia_object', ?)", (db.now(),))
    _cached("pr_watch")
    db.execute("INSERT INTO queue_status (object_id, labeler, status) VALUES ('pr_watch', 'pr_tester', 'watch')")
    _cached("pr_random", source="antares_random_lsst")
    _cached("pr_example")
    db.prune_cache(4, keep=["pr_example"])
    for oid in ("pr_lab", "pr_list", "pr_watch", "pr_random", "pr_example"):
        assert _has_cache(oid), oid


def test_features_notice_a_pruned_fetch():
    """When the prune drops an object's ANTARES fetch but leaves a newer one of another kind, features_for
    must not hand back the features it remembered, and similar._raw must skip the object rather than fail
    (it read the missing payload and 500'd the similar page on a server that had been up a while)."""
    from dozynki import rejection, similar

    _cached("pr_mixed")
    db.cache_put("pr_mixed", "crossmatch", {})  # recent, so the prune keeps it and the newest stamp holds
    rejection._features_memo["pr_mixed"] = ((db.query(
        "SELECT MAX(fetched_at) t FROM cache WHERE object_id = 'pr_mixed'")[0]["t"]), {"stale": True})
    db.prune_cache(4)
    assert not db.cache_get("pr_mixed", "antares")
    assert rejection.features_for(["pr_mixed"])["pr_mixed"] != {"stale": True}
    rejection._features_memo["pr_mixed"] = (None, {"stale": True})  # however the memo got there
    assert similar._raw(["pr_mixed"]) == {}
