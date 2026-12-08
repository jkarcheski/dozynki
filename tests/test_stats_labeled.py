"""The home page's "labeled" tile counts every object a labeler labeled, like the leaderboard, and says where
those are now in their queue."""

from dozynki import db


def _label(oid, who):
    db.add_label({"object_id": oid, "phase": "blind", "klass": "agn", "labeler": who, "created_at": db.now()})


def test_labeled_matches_the_leaderboard_and_splits_by_status():
    who = "tile-tester"
    for oid, status in [("st_done", "labeled"), ("st_watch", "watch"), ("st_back", None), ("st_cleared", "cleared")]:
        _label(oid, who)
        if status:
            db.set_status(oid, who, status)
    _label("st_done", who)  # a second label on one object counts once
    got = db.stats(who)["labeled"]
    assert got == {"total": 4, "done": 1, "watch": 1, "requeued": 1, "cleared": 1, "skipped": 0}
    board = next(r for r in db.leaderboard() if r["labeler"] == who)
    assert board["objects"] == got["total"]
