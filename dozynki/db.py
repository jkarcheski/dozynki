"""SQLite storage: the labeling queue, cached broker payloads, and labels."""

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from .config import DB_PATH, LABELER, SELDON_VERSION

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    object_id      TEXT PRIMARY KEY,   -- LSST diaObjectId
    antares_locus  TEXT,
    ra             REAL,
    dec            REAL,
    source         TEXT NOT NULL,      -- how it entered the queue (selection function)
    source_params  TEXT,               -- JSON: query, seed, etc.
    added_at       TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending'   -- pending | labeled | skipped | watch | screening | filtered
);
CREATE TABLE IF NOT EXISTS cache (
    object_id   TEXT NOT NULL,
    kind        TEXT NOT NULL,         -- antares | alerce | babamul | xmatch | yse:<labeler> | ...
    fetched_at  TEXT NOT NULL,
    payload     TEXT NOT NULL,
    PRIMARY KEY (object_id, kind)
);
CREATE TABLE IF NOT EXISTS labels (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    object_id    TEXT NOT NULL,
    phase        TEXT NOT NULL,        -- blind | revealed
    klass        TEXT NOT NULL,
    subclass     TEXT,
    is_real      INTEGER,
    confidence   TEXT,
    flags        TEXT,                 -- JSON list
    host         TEXT,                 -- JSON: chosen host or {"hostless": true}
    notes        TEXT,
    labeler      TEXT,
    created_at   TEXT NOT NULL,
    snapshot     TEXT,                 -- JSON: what the labeler saw (n alerts, last mjd, fetch times, sources that came late)
    app_version  TEXT
);
CREATE INDEX IF NOT EXISTS labels_object ON labels(object_id);
CREATE TABLE IF NOT EXISTS night_pulls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    night       TEXT NOT NULL,         -- Rubin dayObs, YYYY-MM-DD
    filters     TEXT,                  -- JSON: filter bar at pull time
    object_ids  TEXT NOT NULL,         -- JSON list: the objects in this batch
    pulled_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS night_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    night       TEXT NOT NULL,         -- Rubin dayObs, YYYY-MM-DD
    screen      TEXT NOT NULL,         -- saved filter name
    version     TEXT NOT NULL,         -- its pipeline's hash then (rejection.version)
    pipeline    TEXT NOT NULL,         -- JSON: the resolved pipeline then
    seed        INTEGER NOT NULL,      -- the random order passing objects were queued in
    state       TEXT NOT NULL,         -- counting | listing | done | error (nightrun.py)
    n_night     INTEGER,               -- LSST objects alerting that night
    n_listed    INTEGER,               -- left after the rules ANTARES applies itself
    n_passed    INTEGER,               -- left after every rule the listing answers; all queued
    object_ids  TEXT,                  -- JSON list: those objects, in queue order
    error       TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS rejection_pipelines (
    version     TEXT PRIMARY KEY,      -- hash of the resolved pipeline (rejection.py)
    config      TEXT NOT NULL,         -- JSON list of {"rule", **params}
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejections (
    object_id   TEXT NOT NULL,
    version     TEXT NOT NULL,
    step        TEXT NOT NULL,         -- rule name with params, e.g. gaia_star[max_sep=1.0]
    decision    INTEGER,               -- 1 reject, 0 keep, NULL not enough data (kept)
    evaluated_at TEXT NOT NULL,
    PRIMARY KEY (object_id, version, step)
);
CREATE TABLE IF NOT EXISTS saved_pipelines (
    name        TEXT PRIMARY KEY,      -- chosen in the filter lab
    config      TEXT NOT NULL,         -- JSON list of {"rule", **params}, in order
    note        TEXT,                  -- free text, e.g. the questionnaire's answers
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
-- purchases and wearing are from the old farm shop; nothing writes them now, kept for their rows.
CREATE TABLE IF NOT EXISTS purchases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    labeler     TEXT NOT NULL,
    item        TEXT NOT NULL,         -- old shop item key
    price       INTEGER NOT NULL,      -- coins paid then
    bought_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wearing (
    labeler     TEXT NOT NULL,
    slot        TEXT NOT NULL,         -- hat, hair, outfit or boots
    item        TEXT NOT NULL,         -- old wardrobe item key
    PRIMARY KEY (labeler, slot)
);
CREATE TABLE IF NOT EXISTS queue_status (
    object_id   TEXT NOT NULL,
    labeler     TEXT NOT NULL,
    status      TEXT NOT NULL,         -- labeled | skipped | watch; no row means still to vet for this labeler
    PRIMARY KEY (object_id, labeler)
);
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    handle      TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- also the labeler name on their labels
    password    TEXT NOT NULL,         -- scrypt hash (accounts.py)
    email_hash  TEXT NOT NULL,         -- scrypt hash of the lower-cased email; the address itself is never stored
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS yse_logins (
    labeler     TEXT PRIMARY KEY,      -- a profile's handle, or the install's labeler without profiles
    username    TEXT NOT NULL,
    password    TEXT NOT NULL,         -- encrypted (yse.py); YSE PZ's API needs it back, so it can't be a hash
    saved_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_switches (
    labeler     TEXT PRIMARY KEY,
    off         TEXT NOT NULL          -- JSON list of the data sources (switches.py) this labeler switched off
);
CREATE TABLE IF NOT EXISTS lasair_tokens (
    labeler     TEXT PRIMARY KEY,      -- as in yse_logins
    token       TEXT NOT NULL,         -- encrypted with the YSE PZ key (lasair.py)
    saved_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,      -- sha256 of the cookie value
    user_id     INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS night_sizes (
    night       TEXT PRIMARY KEY,      -- Rubin dayObs, YYYY-MM-DD
    n_objects   INTEGER NOT NULL,      -- LSST objects whose first ANTARES alert came that night (coverage.py)
    counted_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ztf_night_sizes (
    night       TEXT PRIMARY KEY,      -- UTC date, YYYY-MM-DD
    n_objects   INTEGER NOT NULL,      -- ZTF objects whose first ANTARES alert came that night (coverage.py)
    counted_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS object_lists (
    name        TEXT PRIMARY KEY,      -- chosen when the list is loaded (lists.py)
    owner       TEXT,                  -- labeler who loaded it, the only one who may add to or delete it
    note        TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS list_members (
    list        TEXT NOT NULL,
    object_id   TEXT NOT NULL,         -- LSST diaObjectId, also in queue
    entry       TEXT NOT NULL,         -- the line it came from, as given
    kind        TEXT NOT NULL,         -- how it was resolved: dia_object | lsst_alert | ztf_alert | locus | coords
    sep_arcsec  REAL,                  -- coordinates (and ZTF alerts): distance to the object found
    added_at    TEXT NOT NULL,
    PRIMARY KEY (list, object_id)
);
CREATE TABLE IF NOT EXISTS daily_settings (
    labeler     TEXT PRIMARY KEY,
    config      TEXT NOT NULL,         -- JSON: which jobs run and when (daily.DEFAULTS)
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS slack_webhooks (
    labeler     TEXT PRIMARY KEY,
    webhook     TEXT NOT NULL,         -- encrypted (slack.py), with the key that encrypts YSE PZ passwords
    saved_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    labeler     TEXT NOT NULL,
    night       TEXT NOT NULL,         -- Rubin dayObs the report covers, YYYY-MM-DD
    state       TEXT NOT NULL,         -- running | done | error
    pid         INTEGER,               -- process running it, so a stopped one can be told from a running one
    headline    TEXT,                  -- "12 new objects to vet", the email's subject
    report      TEXT,                  -- JSON: each job's results (daily.py)
    emailed     TEXT,                  -- "sent", the reason it wasn't, or NULL
    error       TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    read_at     TEXT
);
CREATE TABLE IF NOT EXISTS fast_alerts (  -- objects the fast-transient watch posted (fastwatch.py), once each
    labeler     TEXT NOT NULL,
    object_id   TEXT NOT NULL,
    rise_rate   REAL,                  -- mag/day when posted
    first_mjd   REAL,
    sent_at     TEXT NOT NULL,
    PRIMARY KEY (labeler, object_id)
);
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash  TEXT PRIMARY KEY,      -- sha256 of the emailed token
    user_id     INTEGER NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


_conn = connect()
_conn.executescript(SCHEMA)

# Columns added after the first release; ALTER keeps existing databases and labels.
MIGRATIONS = {
    "labels": {"alt_classes": "TEXT"},  # JSON list of "could also be" classes
    # locus summary used by the queue filters (filters.py); NULL until fetched
    "queue": {"n_det": "INTEGER", "first_mjd": "REAL", "last_mjd": "REAL",
              # filtered mode (screen.py): saved filter name the pull was screened with (NULL in random mode),
              # and its verdict: "kept", the rejecting step, or "error" (couldn't fetch, so kept)
              "screen": "TEXT", "screen_result": "TEXT",
              "screened_at": "TEXT"},  # when screen.py gave its verdict
    # night batches: the random order (seed), where this batch starts in it, and the night's size then
    "night_pulls": {"seed": "INTEGER", "start": "INTEGER", "n_matching": "INTEGER"},
    # labeler who saved the filter, the only one who may overwrite or delete it; NULL for filters from before
    "saved_pipelines": {"owner": "TEXT"},
    # when the labeler closed the pop-up about a report's failed jobs (daily.alert)
    "daily_reports": {"dismissed_at": "TEXT",
                      "slacked": "TEXT"},  # "sent", the reason it wasn't, or NULL, like emailed
}
for _table, _cols in MIGRATIONS.items():
    _have = {r["name"] for r in _conn.execute(f"PRAGMA table_info({_table})")}
    for _col, _type in _cols.items():
        if _col not in _have:
            _conn.execute(f"ALTER TABLE {_table} ADD COLUMN {_col} {_type}")
# Night pulls from before batches took the whole night at once: one batch covering it.
_conn.execute("UPDATE night_pulls SET seed = 0, start = 0, n_matching = json_array_length(object_ids) "
              "WHERE seed IS NULL AND json_array_length(object_ids) > 0")
# Labeled, skipped and watched were once one status for everyone; now they are each labeler's own
# (queue_status), and queue.status keeps only whether an object is ready: pending | screening | filtered.
# A labeled or watched object goes to its latest labeler, a skipped one to this install's labeler.
_conn.execute("INSERT OR IGNORE INTO queue_status (object_id, labeler, status) "
              "SELECT q.object_id, COALESCE((SELECT COALESCE(l.labeler, 'anonymous') FROM labels l "
              "WHERE l.object_id = q.object_id ORDER BY l.id DESC LIMIT 1), ?), q.status "
              "FROM queue q WHERE q.status IN ('labeled', 'skipped', 'watch')", (LABELER,))
_conn.execute("UPDATE queue SET status = 'pending' WHERE status IN ('labeled', 'skipped', 'watch')")
# YSE PZ matches were once cached per object with a server-wide login; now they are each labeler's own.
_conn.execute("DELETE FROM cache WHERE kind = 'yse'")
# SELDON's fits were once cached per labeler only ("seldon:<labeler>"); now per model version too
# ("seldon@<version>:<labeler>", assemble.seldon_kind). Those from before are this version's. The single-fit form
# before that ("seldon") is dropped.
_conn.execute("DELETE FROM cache WHERE kind = 'seldon'")
if SELDON_VERSION:
    _conn.execute("INSERT OR IGNORE INTO cache (object_id, kind, fetched_at, payload) "
                  "SELECT object_id, 'seldon@' || ? || ':' || substr(kind, 8), fetched_at, json_set(payload, '$.version', ?) "
                  "FROM cache WHERE kind LIKE 'seldon:%'", (SELDON_VERSION, SELDON_VERSION))
    _conn.execute("DELETE FROM cache WHERE kind LIKE 'seldon:%'")
_conn.commit()


def execute(sql, params=()):
    with _lock:
        cur = _conn.execute(sql, params)
        _conn.commit()
        return cur


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]


def add_to_queue(object_id, antares_locus, ra, dec, source, source_params, summary=None, screen=None):
    """Queue an object; with screen (a saved filter name) it waits as 'screening' for screen.py.

    An object already queued by a filtered-mode pull is taken over by a random-mode pull, so random
    mode stays random even for objects a filter threw away. One already labeled keeps its labels and
    joins the random sample anyway (dropping it would bias the sample against what filters keep);
    source_params records the filter it was first vetted under.
    """
    summary = summary or {}
    row = (str(object_id), antares_locus, ra, dec, source, json.dumps(source_params), now(),
           summary.get("n_det"), summary.get("first_mjd"), summary.get("last_mjd"), screen,
           "screening" if screen else "pending")
    cur = execute(
        "INSERT OR IGNORE INTO queue (object_id, antares_locus, ra, dec, source, source_params, added_at, "
        "n_det, first_mjd, last_mjd, screen, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
    if cur.rowcount or screen:
        return cur.rowcount
    old = query("SELECT screen FROM queue WHERE object_id = ? AND screen IS NOT NULL", (str(object_id),))
    if not old:
        return 0
    if query("SELECT 1 FROM labels WHERE object_id = ? LIMIT 1", (str(object_id),)):
        source_params = {**source_params, "first_vetted_in_screen": old[0]["screen"]}
    return execute("UPDATE queue SET source = ?, source_params = ?, added_at = ?, screen = NULL, screen_result = NULL, "
                   "status = 'pending' WHERE object_id = ? AND screen IS NOT NULL",
                   (source, json.dumps(source_params), now(), str(object_id))).rowcount


def add_many_screening(rows, screen, rescreen=()):
    """Queue (object_id, antares_locus, ra, dec, source, source_params, summary) rows as 'screening'
    in one transaction, keeping their order; returns how many were new.

    An object another filter pulled earlier is taken over and screened again with this one, so a
    run's counts are this filter's verdicts; one cleared from this filter's haystack is screened again
    too, and so is one in rescreen (object ids: alerts newer than someone's label, nightrun.py) that this
    filter already holds. Either way a cleared object comes back, while labels, skips and the watchlist stay;
    the summary (n_det, first and last alert) is the listing's, so screen.py sees the light curve has grown.
    Random-mode objects are left as they are."""
    t = now()
    rows = [(str(oid), locus, ra, dec, source, params, sm) for oid, locus, ra, dec, source, params, sm in rows]
    with _lock:
        before = _conn.total_changes
        _conn.executemany(
            "INSERT OR IGNORE INTO queue (object_id, antares_locus, ra, dec, source, source_params, added_at, "
            "n_det, first_mjd, last_mjd, screen, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'screening')",
            [(oid, locus, ra, dec, source, json.dumps(params), t, sm.get("n_det"), sm.get("first_mjd"),
              sm.get("last_mjd"), screen) for oid, locus, ra, dec, source, params, sm in rows])
        added = _conn.total_changes - before
        held = {r[0]: r[1] for r in _conn.execute(
            "SELECT object_id, screen FROM queue WHERE screen IS NOT NULL AND (screen != ? OR EXISTS "
            "(SELECT 1 FROM queue_status s WHERE s.object_id = queue.object_id AND s.status = 'cleared'))", (screen,))}
        if rescreen:
            rescreen = {str(o) for o in rescreen}
            held |= {r[0]: r[1] for r in _conn.execute("SELECT object_id, screen FROM queue WHERE screen = ?", (screen,))
                     if r[0] in rescreen and r[0] not in held}
        moved = [(source, json.dumps({**params, **({"taken_from_screen": held[oid]} if held[oid] != screen else {})}),
                  t, screen, sm.get("n_det"), sm.get("first_mjd"), sm.get("last_mjd"), oid)
                 for oid, locus, ra, dec, source, params, sm in rows if oid in held]
        _conn.executemany("UPDATE queue SET source = ?, source_params = ?, added_at = ?, screen = ?, screen_result = NULL, "
                          "status = 'screening', n_det = COALESCE(?, n_det), first_mjd = COALESCE(?, first_mjd), "
                          "last_mjd = COALESCE(?, last_mjd) WHERE object_id = ?", moved)
        _conn.executemany("DELETE FROM queue_status WHERE object_id = ? AND status = 'cleared'", [(m[-1],) for m in moved])
        _conn.commit()
        return added


def add_night_run(night, screen, version, pipeline, seed):
    return execute("INSERT INTO night_runs (night, screen, version, pipeline, seed, state, started_at) "
                   "VALUES (?, ?, ?, ?, ?, 'counting', ?)",
                   (night, screen, version, json.dumps(pipeline), seed, now())).lastrowid


def update_night_run(run_id, **fields):
    if "object_ids" in fields:
        fields["object_ids"] = json.dumps(fields["object_ids"])
    if fields.get("state") in ("done", "error"):
        fields["finished_at"] = now()
    execute(f"UPDATE night_runs SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), run_id))


def night_runs(screen=None):
    rows = query("SELECT * FROM night_runs" + (" WHERE screen = ?" if screen else "") + " ORDER BY id",
                 (screen,) if screen else ())
    return [r | {"pipeline": json.loads(r["pipeline"]), "object_ids": json.loads(r["object_ids"] or "[]")} for r in rows]


def set_screened(object_id, status, result):
    # only while still waiting: a random-mode pull may have taken the object over meanwhile
    cur = execute("UPDATE queue SET status = ?, screen_result = ?, screened_at = ? WHERE object_id = ? AND status = 'screening'",
                  (status, result, now(), object_id))
    if cur.rowcount and status == "filtered":
        forget_rejected(object_id)


def forget_rejected(object_id=None):
    """Drop what was fetched to screen objects a filter threw away (one, or every one), so a rejected
    object is just its queue row: id, filter (screen), rejecting step (screen_result) and screened_at.
    Labeled objects and object-list members keep their cache, which the analysis pages use; opening
    any of them again fetches afresh."""
    one, params = ("AND object_id = ?", (object_id,)) if object_id else ("", ())
    rejected = f"SELECT object_id FROM queue WHERE status = 'filtered' {one}"
    with _lock:
        _conn.execute(f"DELETE FROM cache WHERE object_id IN ({rejected}) "
                      "AND object_id NOT IN (SELECT object_id FROM labels) "
                      "AND object_id NOT IN (SELECT object_id FROM list_members)", params)
        _conn.execute(f"DELETE FROM rejections WHERE object_id IN ({rejected})", params)
        _conn.commit()


RANDOM_SAMPLE = ("antares_random_lsst", "ztf_random")  # evaluate.RANDOM_SOURCES: the filter lab's population


def prune_cache(days, keep=()):
    """Drop cached fetches older than days for objects nobody needs kept: not labeled, not on an object list
    or anyone's watchlist, not in the random sample (the filter lab, sky map and similar page use their cached
    payload) and not in keep (the example gallery's picks). Opening one again fetches afresh. Returns rows dropped."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    keep = list(keep)
    marks = ",".join("?" * len(keep))
    with _lock:
        cur = _conn.execute(
            "DELETE FROM cache WHERE fetched_at < ? "
            "AND object_id NOT IN (SELECT object_id FROM labels) "
            "AND object_id NOT IN (SELECT object_id FROM list_members) "
            "AND object_id NOT IN (SELECT object_id FROM queue_status WHERE status = 'watch') "
            f"AND object_id NOT IN (SELECT object_id FROM queue WHERE source IN ({','.join('?' * len(RANDOM_SAMPLE))}))"
            + (f" AND object_id NOT IN ({marks})" if keep else ""),
            (cutoff, *RANDOM_SAMPLE, *keep))
        _conn.commit()
        return cur.rowcount


# Objects rejected before screened_at: when their decisions were saved, then drop what screening fetched.
execute("UPDATE queue SET screened_at = (SELECT MAX(evaluated_at) FROM rejections r WHERE r.object_id = queue.object_id) "
        "WHERE status = 'filtered' AND screened_at IS NULL")
forget_rejected()


def mode_counts(screen, labeler):
    """Queue counts within one mode (screen None is random mode), with pending meaning still to vet for this labeler."""
    rows = query("SELECT status, COUNT(*) n FROM queue WHERE screen IS ? AND status != 'pending' GROUP BY status", (screen,))
    return {r["status"]: r["n"] for r in rows} | {"pending": count_pending(labeler, "screen IS ?", (screen,))}


def _not_done(labeler):
    """WHERE over queue rows this labeler hasn't labeled, skipped or put on their watchlist."""
    return "NOT EXISTS (SELECT 1 FROM queue_status s WHERE s.object_id = queue.object_id AND s.labeler = ?)", (labeler,)


# List mode vets every object on the list, including ones a filtered-mode run is screening or threw away.
READY = "status = 'pending'"
ANY_STATUS = "status IN ('pending', 'screening', 'filtered')"


def next_pending(labeler, limit=1, exclude=(), where="", params=(), ready=READY):
    done, done_params = _not_done(labeler)
    marks = ",".join("?" * len(exclude))
    extra = f"AND object_id NOT IN ({marks})" if exclude else ""
    extra += f" AND {where}" if where else ""
    return query(
        f"SELECT * FROM queue WHERE {ready} AND {done} {extra} ORDER BY added_at, rowid LIMIT ?",
        (*done_params, *exclude, *params, limit),
    )


def count_pending(labeler, where="", params=(), ready=READY):
    done, done_params = _not_done(labeler)
    return query(f"SELECT COUNT(*) n FROM queue WHERE {ready} AND {done}{' AND ' + where if where else ''}",
                 (*done_params, *params))[0]["n"]


def clear_pending(labeler, where="", params=(), ready=READY):
    """Take everything waiting for this labeler out of their queue (status 'cleared', theirs only);
    returns how many. Nothing is deleted, so other labelers and the filter lab keep the objects."""
    done, done_params = _not_done(labeler)
    return execute(f"INSERT OR IGNORE INTO queue_status (object_id, labeler, status) SELECT object_id, ?, 'cleared' "
                   f"FROM queue WHERE {ready} AND {done}{' AND ' + where if where else ''}",
                   (labeler, *done_params, *params)).rowcount


def pending_missing_summary():
    return query("SELECT object_id, antares_locus FROM queue WHERE status = 'pending' AND n_det IS NULL")


def set_summary(object_id, summary):
    execute("UPDATE queue SET n_det = ?, first_mjd = ?, last_mjd = ? WHERE object_id = ?",
            (summary.get("n_det"), summary.get("first_mjd"), summary.get("last_mjd"), object_id))


def get_queue_item(object_id):
    rows = query("SELECT * FROM queue WHERE object_id = ?", (object_id,))
    return rows[0] if rows else None


def set_status(object_id, labeler, status):
    """This labeler's own status for an object (labeled | skipped | watch | cleared); None puts it back in their queue."""
    if status is None:
        execute("DELETE FROM queue_status WHERE object_id = ? AND labeler = ?", (object_id, labeler))
    else:
        execute("INSERT OR REPLACE INTO queue_status (object_id, labeler, status) VALUES (?, ?, ?)",
                (object_id, labeler, status))


VETTED = ("labeled", "watch")  # the statuses an object with alerts newer than its label leaves (skipped stays)


def _mjd(iso):
    t = datetime.fromisoformat(iso)
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp() / 86400 + 40587  # stamps are UTC


def _vetted_labels(object_ids):
    """[(object_id, labeler, latest label time as MJD)] for each labeler who labeled (or watches) one of these."""
    out, ids = [], [str(o) for o in object_ids]
    for i in range(0, len(ids), 900):  # under SQLite's limit on ? per statement
        chunk = ids[i:i + 900]
        out += [(r["object_id"], r["labeler"], _mjd(r["at"])) for r in query(
            f"SELECT s.object_id, s.labeler, MAX(l.created_at) AS at FROM queue_status s "
            f"JOIN labels l ON l.object_id = s.object_id AND COALESCE(l.labeler, 'anonymous') = s.labeler "
            f"WHERE s.status IN ({','.join('?' * len(VETTED))}) AND s.object_id IN ({','.join('?' * len(chunk))}) "
            f"GROUP BY s.object_id, s.labeler", (*VETTED, *chunk))]
    return out


def labeled_before(newest):
    """Of {object_id: MJD of its newest alert}, the ids someone labeled (or watches) since before that alert."""
    newest = {str(k): v for k, v in newest.items() if v is not None}
    return {oid for oid, _, at in _vetted_labels(newest) if at < newest[oid]}


def requeue_if_newer(object_id, newest_mjd):
    """Put object_id back in the queue of each labeler whose latest label predates its newest alert (newest_mjd):
    their labels and the alert history stay, only the labeled/watch status goes. Returns those labelers."""
    back = [lab for _, lab, at in _vetted_labels([object_id]) if at < newest_mjd]
    for lab in back:
        set_status(object_id, lab, None)
    return back


def watched(labeler):
    return query("SELECT q.* FROM queue q JOIN queue_status s USING (object_id) WHERE s.labeler = ? AND s.status = 'watch'",
                 (labeler,))


def watchlist(labeler, since=None):
    """This labeler's watched objects with the label that put each on the list, newest first;
    since (YYYY-MM-DD, UTC) keeps those flagged on or after that day.

    On the list means their latest label has the watch flag (or the object is parked as 'watch'): putting it back
    in the queue (by hand, a recheck or newer alerts) keeps it here, with in_queue set while it waits to be vetted,
    until it is labeled again without "watch"."""
    return query("""
        SELECT q.object_id, q.antares_locus, q.ra, q.dec, l.klass, l.subclass, l.confidence, l.flags, l.notes,
               l.phase, l.created_at AS flagged_at, s.status IS NULL AND q.status = 'pending' AS in_queue
        FROM labels l JOIN queue q USING (object_id)
        LEFT JOIN queue_status s ON s.object_id = l.object_id AND s.labeler = ?
        WHERE l.id IN (SELECT MAX(id) FROM labels WHERE COALESCE(labeler, 'anonymous') = ? GROUP BY object_id)
          AND (s.status = 'watch' OR EXISTS (SELECT 1 FROM json_each(l.flags) WHERE value = 'watch'))
          AND (? IS NULL OR l.created_at >= ?)
        ORDER BY l.created_at DESC""", (labeler, labeler, since, since))


def back_to_queue(object_id, labeler):
    """Put one of this labeler's watched objects in their queue: their status goes (watch, or cleared), and if a filter
    threw it out it is ready again (its screen_result stays). False if it isn't on their watchlist or already waits."""
    row = next((r for r in watchlist(labeler) if r["object_id"] == object_id), None)
    if row is None or row["in_queue"]:
        return False
    set_status(object_id, labeler, None)
    execute("UPDATE queue SET status = 'pending' WHERE object_id = ? AND status = 'filtered'", (object_id,))
    return True


def transients(labeler, also=False):
    return labeled_as(labeler, "transient", also)


def labeled_as(labeler, klass, also=False):
    """This labeler's objects whose latest label is klass, newest first; also=True instead keeps those
    with another primary class that list klass as a "could also be"."""
    test = ("l.klass != :k AND EXISTS (SELECT 1 FROM json_each(l.alt_classes) WHERE value = :k)"
            if also else "l.klass = :k")
    return query(f"""
        SELECT l.object_id, q.antares_locus, q.ra, q.dec, l.klass, l.alt_classes, l.subclass, l.confidence, l.flags,
               l.phase, l.created_at AS labeled_at
        FROM labels l LEFT JOIN queue q USING (object_id)
        WHERE l.id IN (SELECT MAX(id) FROM labels WHERE labeler = :who GROUP BY object_id) AND {test}
        ORDER BY l.created_at DESC""", {"who": labeler, "k": klass})


# kind -> function applied to a cached payload as it's read (crossmatch.expand for "xmatch", registered there)
READERS = {}


def cache_get(object_id, kind):
    rows = query("SELECT payload, fetched_at FROM cache WHERE object_id = ? AND kind = ?", (object_id, kind))
    if not rows:
        return None
    data = json.loads(rows[0]["payload"])
    return {"fetched_at": rows[0]["fetched_at"], "data": READERS[kind](data) if kind in READERS else data}


def cache_rewrite(object_id, kind, data):
    """Replace a cached payload with a smaller form of the same fetch, keeping when it was fetched."""
    execute("UPDATE cache SET payload = ? WHERE object_id = ? AND kind = ?",
            (json.dumps(data, default=str), object_id, kind))


def cache_put(object_id, kind, data):
    execute(
        "INSERT OR REPLACE INTO cache (object_id, kind, fetched_at, payload) VALUES (?, ?, ?, ?)",
        (object_id, kind, now(), json.dumps(data, default=str)),
    )


def add_label(row):
    cols = ",".join(row)
    marks = ",".join("?" * len(row))
    return execute(f"INSERT INTO labels ({cols}) VALUES ({marks})", tuple(row.values())).lastrowid


def set_snapshot(label_id, snapshot):
    execute("UPDATE labels SET snapshot = ? WHERE id = ?", (json.dumps(snapshot), label_id))


def labels_for(object_id, labeler):
    """One labeler's labels of an object: everyone vets blind, so nobody sees another's labels here."""
    return query("SELECT * FROM labels WHERE object_id = ? AND COALESCE(labeler, 'anonymous') = ? ORDER BY id",
                 (object_id, labeler))


def save_pipeline(version, config):
    execute("INSERT OR IGNORE INTO rejection_pipelines (version, config, created_at) VALUES (?, ?, ?)",
            (version, json.dumps(config), now()))


def saved_pipelines():
    return [r | {"config": json.loads(r["config"])} for r in query("SELECT * FROM saved_pipelines ORDER BY updated_at DESC")]


def get_saved_pipeline(name):
    rows = query("SELECT config FROM saved_pipelines WHERE name = ?", (name,))
    return json.loads(rows[0]["config"]) if rows else None


def saved_pipeline_owner(name):
    """(exists, owner) for a saved filter; owner is None for one saved before filters had owners."""
    rows = query("SELECT owner FROM saved_pipelines WHERE name = ?", (name,))
    return (True, rows[0]["owner"]) if rows else (False, None)


def put_saved_pipeline(name, config, note=None, owner=None):
    """Create or overwrite by name; overwriting keeps created_at, and the owner unless there was none."""
    t = now()
    execute("INSERT INTO saved_pipelines (name, config, note, created_at, updated_at, owner) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET config = excluded.config, note = excluded.note, updated_at = excluded.updated_at, "
            "owner = COALESCE(saved_pipelines.owner, excluded.owner)",
            (name, json.dumps(config), note, t, t, owner))


def delete_saved_pipeline(name):
    return execute("DELETE FROM saved_pipelines WHERE name = ?", (name,)).rowcount


def object_lists():
    """Every object list with its size, newest first."""
    return query("SELECT l.*, (SELECT COUNT(*) FROM list_members m WHERE m.list = l.name) n "
                 "FROM object_lists l ORDER BY updated_at DESC")


def object_list_owner(name):
    """(exists, owner) for an object list."""
    rows = query("SELECT owner FROM object_lists WHERE name = ?", (name,))
    return (True, rows[0]["owner"]) if rows else (False, None)


def add_list_members(name, owner, note, members):
    """Create the list if new, and add (queue_row, entry, kind, sep_arcsec) members, queue_row being
    (object_id, antares_locus, ra, dec, source, source_params, summary). Objects already queued keep
    their queue row (source, mode, status), so loading a list never moves an object out of another mode.
    Returns how many objects were new to the list and how many new to the queue."""
    t = now()
    with _lock:
        _conn.execute("INSERT INTO object_lists (name, owner, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
                      "ON CONFLICT(name) DO UPDATE SET updated_at = excluded.updated_at, note = COALESCE(excluded.note, note)",
                      (name, owner, note, t, t))
        before = _conn.total_changes
        _conn.executemany(
            "INSERT OR IGNORE INTO queue (object_id, antares_locus, ra, dec, source, source_params, added_at, "
            "n_det, first_mjd, last_mjd, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
            [(str(oid), locus, ra, dec, source, json.dumps(params), t, sm.get("n_det"), sm.get("first_mjd"), sm.get("last_mjd"))
             for (oid, locus, ra, dec, source, params, sm), *_ in members])
        queued = _conn.total_changes - before
        before = _conn.total_changes
        _conn.executemany("INSERT OR IGNORE INTO list_members (list, object_id, entry, kind, sep_arcsec, added_at) "
                          "VALUES (?, ?, ?, ?, ?, ?)",
                          [(name, str(row[0]), entry, kind, sep, t) for row, entry, kind, sep in members])
        added = _conn.total_changes - before
        _conn.commit()
    return added, queued


def list_object_ids(name):
    return {r["object_id"] for r in query("SELECT object_id FROM list_members WHERE list = ?", (name,))}


def delete_object_list(name):
    """The list and its membership; its objects stay queued, with any labels."""
    execute("DELETE FROM list_members WHERE list = ?", (name,))
    return execute("DELETE FROM object_lists WHERE name = ?", (name,)).rowcount


def save_rejections(object_id, version, decisions):
    with _lock:
        _conn.executemany(
            "INSERT OR REPLACE INTO rejections (object_id, version, step, decision, evaluated_at) VALUES (?, ?, ?, ?, ?)",
            [(object_id, version, step, None if d is None else int(d), now()) for step, d in decisions.items()],
        )
        _conn.commit()


def add_night_pull(night, filters, object_ids, seed, start, n_matching):
    return execute("INSERT INTO night_pulls (night, filters, object_ids, pulled_at, seed, start, n_matching) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (night, json.dumps(filters), json.dumps(object_ids), now(), seed, start, n_matching)).lastrowid


def night_pulls():
    # rows without a seed are empty whole-night pulls from before nights were sampled in batches
    return [r | {"filters": json.loads(r["filters"] or "{}"), "object_ids": json.loads(r["object_ids"])}
            for r in query("SELECT * FROM night_pulls WHERE seed IS NOT NULL ORDER BY id")]


def stats(labeler):
    """This labeler's queue (pending in every mode, and their labeled / skipped / watch); class tallies over everyone."""
    q = {"pending": count_pending(labeler)}
    q |= {r["status"]: r["n"] for r in query("SELECT status, COUNT(*) n FROM queue_status WHERE labeler = ? GROUP BY status",
                                             (labeler,))}
    q["watch"] = len(watchlist(labeler))  # the watchlist page's count, including watched objects back in the queue
    # Latest label per object decides its class in the tally.
    by_class = query(
        "SELECT klass, COUNT(*) n FROM labels WHERE id IN (SELECT MAX(id) FROM labels GROUP BY object_id) GROUP BY klass"
    )
    changed = query(
        "SELECT COUNT(*) n FROM (SELECT object_id FROM labels GROUP BY object_id "
        "HAVING COUNT(DISTINCT klass) > 1)"
    )[0]["n"]
    # Every object this labeler has labeled (the leaderboard's count), by where it is now in their queue: an object
    # leaves "labeled" when it's watched, comes back after a newer alert (requeue_if_newer, the daily recheck), or
    # is then cleared; its labels stay either way.
    where = {r["st"]: r["n"] for r in query(
        "SELECT COALESCE(s.status, 'requeued') st, COUNT(*) n FROM (SELECT DISTINCT object_id FROM labels WHERE labeler = ?) l "
        "LEFT JOIN queue_status s ON s.object_id = l.object_id AND s.labeler = ? GROUP BY st", (labeler, labeler))}
    labeled = {"total": sum(where.values()), "done": where.get("labeled", 0), "watch": where.get("watch", 0),
               "requeued": where.get("requeued", 0), "cleared": where.get("cleared", 0), "skipped": where.get("skipped", 0)}
    return {"queue": q, "labeled": labeled, "by_class": {r["klass"]: r["n"] for r in by_class}, "revised_after_reveal": changed}


# Guests label as "guest:<random id>" (accounts.py); the leaderboard counts them together.
WHO = "CASE WHEN labeler LIKE 'guest:%' THEN 'guests' ELSE COALESCE(labeler, 'anonymous') END"


def leaderboard(days=7):
    """Objects labeled per labeler (guests as one), overall and in the last `days` days, most first."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    return query(
        f"SELECT {WHO} labeler, COUNT(DISTINCT object_id) objects, "
        "COUNT(DISTINCT CASE WHEN phase = 'blind' THEN object_id END) blind, "
        "COUNT(DISTINCT CASE WHEN created_at >= ? THEN object_id END) recent, MAX(created_at) last_at "
        f"FROM labels GROUP BY {WHO} ORDER BY objects DESC, labeler",
        (since,),
    )
