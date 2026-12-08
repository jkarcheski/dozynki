"""Per-labeler progress through sampled nights (sources.antares_night) and whole-night filter runs (nightrun.py)."""

from collections import Counter, defaultdict

from . import db, sources


def nights(labeler, vetted=None):
    """Sampled nights, one row per (night, detection minimum, mode), random mode and lowest minimum first.

    In filtered mode (screen: a saved filter's name) objects the filter threw away don't need vetting.
    """
    if vetted is None:
        vetted = {r["object_id"] for r in db.query(
            "SELECT DISTINCT object_id FROM labels WHERE COALESCE(labeler, 'anonymous') = ?", (labeler,))}
    status = {r["object_id"]: r["status"] for r in db.query("SELECT object_id, status FROM queue")}
    groups = defaultdict(list)
    for p in db.night_pulls():
        groups[(p["night"], p["filters"].get("min_det") or 1, p["filters"].get("screen") or "")].append(p)
    out = []
    for (night, min_det, screen), batches in sorted(groups.items()):
        ids = list(dict.fromkeys(o for b in batches for o in b["object_ids"]))  # a night pulled twice repeats them
        size = batches[-1]["n_matching"] or 0
        n_vetted = sum(o in vetted for o in ids)
        n_filtered = sum(status.get(o) == "filtered" for o in ids) if screen else 0
        n_screening = sum(status.get(o) == "screening" for o in ids) if screen else 0
        out.append({"night": night, "min_det": min_det, "screen": screen or None, "taken": len(ids), "vetted": n_vetted,
                    "filtered": n_filtered, "screening": n_screening, "n_matching": size,
                    "capped": size >= sources.ES_WINDOW,
                    "done": 0 < size < sources.ES_WINDOW and len(ids) >= size and n_vetted + n_filtered == len(ids)})
    return out


def night_runs(labeler, screen=None, vetted=None):
    """Whole nights run through a saved filter (nightrun.py), newest first: the night's size,
    how many passed the listing rules, and where those are now (being checked, thrown out by
    the full check, passed but vetted before, vetted before but back in the queue with newer alerts, left to vet,
    set aside, and held by another filter)."""
    if vetted is None:
        vetted = {r["object_id"] for r in db.query(
            "SELECT DISTINCT object_id FROM labels WHERE COALESCE(labeler, 'anonymous') = ?", (labeler,))}
    queued = {r["object_id"]: r for r in db.query("SELECT object_id, status, screen FROM queue")}
    marked = {r["object_id"] for r in db.query("SELECT object_id FROM queue_status WHERE labeler = ?", (labeler,))}
    out = []
    for r in reversed(db.night_runs(screen)):
        ids = r.pop("object_ids")
        n = Counter()
        for o in ids:
            q = queued.get(o, {})
            here = q.get("screen") == r["screen"]
            if here and q["status"] in ("screening", "filtered"):
                n[q["status"]] += 1
            elif o in vetted:
                # labeled before, but back in the queue: alerts newer than the label (screen.py) or put back by hand
                n["vetted" if o in marked else "returned"] += 1
            elif not here:
                n["elsewhere"] += 1  # an older run let another filter keep it, so this one never checked it
            elif o in marked:
                n["set_aside"] += 1  # skipped, watched or cleared
            else:
                n["left"] += 1
        out.append({k: r[k] for k in ("id", "night", "screen", "state", "n_night", "n_listed", "n_passed", "error",
                                      "started_at", "finished_at")}
                   | {k: n[k] for k in ("screening", "filtered", "vetted", "returned", "left", "set_aside", "elsewhere")}
                   | {"kept": n["vetted"] + n["returned"] + n["left"] + n["set_aside"],
                      "done": r["state"] == "done" and not n["screening"] and not n["left"] and not n["returned"]})
    return out
