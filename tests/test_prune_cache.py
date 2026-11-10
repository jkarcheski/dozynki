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
