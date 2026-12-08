"""TNS through ANTARES: its match of LSST loci to TNS public objects, as a classification and an object list.

ANTARES matches every locus against its own copy of TNS public objects (antares.tns_matches), so nothing
here downloads TNS. An object's matches are cached as kind "tns" (tns_for, check_tns and build_list
below). tns_class() maps a TNS type onto the DOZYNKI taxonomy (labels.py): a class and, for
transients, a subclass. Most TNS objects are never classified ("AT" names with no type); those map to nothing.

build_list() makes an object list (lists.py) of the LSST loci ANTARES matched to TNS, or only the
classified ones. TNS reports are mostly bright supernovae, and classified ones even more so, so the list
is a sample of what TNS reports, not of the LSST stream. Being a list, it stays out of the analysis pages'
random sample unless chosen as the population.

ANTARES seems to match a locus to TNS only as its alerts arrive, so an object reported to TNS after its last
alert can go unmatched. fetch_matches() then asks ALeRCE's TNS lookup at the object's position
(alerce.tns_matches); those matches carry source "alerce". A cached "no match" is asked again after
RECHECK_SECONDS, since the object may have been reported since.
"""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import assemble, db, lists
from .brokers import alerce, antares

CATALOG = "tns_public_objects"  # ANTARES's catalog name, in a locus's catalogs
LIST_ALL = "TNS (ANTARES match)"
LIST_CLASSIFIED = "TNS classified (ANTARES match)"
WORKERS = 8
RECHECK_SECONDS = 86400  # a cached "no TNS match" is asked again (of ALeRCE) after this long

# TNS types -> (DOZYNKI class, transient subclass), first match wins. Gap transients (ILRT, LRN, LBV
# eruptions, SN impostors) count as SN-like; M-dwarf flares go with CVs and novae. Galaxy, Other,
# Std-spec, FRB, Light-Echo and the simulated Computed-* types map to nothing.
TNS_TYPES = [
    (r"^TDE", "transient", "nuclear"),
    (r"^(Nova|CV|M dwarf)", "transient", "cv_nova"),
    (r"^(Kilonova|FBOT|GRB|Afterglow|Microlensing)", "transient", "fast"),
    (r"^(SN|SLSN|ILRT|LRN|LBV|Impostor|Gap)", "transient", "sn_like"),
    (r"^(AGN|QSO|Blazar|NLS1)", "agn", None),
    (r"^(Varstar|WR|YSO)", "star", None),
]
_TNS_TYPES = [(re.compile(p, re.I), k, s) for p, k, s in TNS_TYPES]


def tns_class(tns_type):
    """(DOZYNKI class, transient subclass) for a TNS type; (None, None) if unclassified or unmapped."""
    for pattern, klass, subclass in _TNS_TYPES:
        if tns_type and pattern.match(tns_type):
            return klass, subclass
    return None, None


def best(matches):
    """The match that speaks for an object: the nearest classified one, else the nearest."""
    by_sep = sorted(matches or [], key=lambda m: m["sep"] if m.get("sep") is not None else 99)
    return next((m for m in by_sep if m.get("type")), by_sep[0] if by_sep else None)


def listed(antares_data):
    """Whether ANTARES lists a TNS match on the locus (its cached payload's catalogs)."""
    return CATALOG in ((antares_data or {}).get("catalogs") or [])


def stale(hit, antares_data):
    """Whether a cached TNS match (db.cache_get(..., "tns"), or None) needs fetching again: never fetched, or cached
    empty while ANTARES's payload now lists a match (checked before the object was reported to TNS) or more than
    RECHECK_SECONDS ago (it may have been reported since, and ANTARES may not have noticed: fetch_matches)."""
    if hit is None:
        return True
    if hit["data"]:
        return False
    if listed(antares_data):
        return True
    age = datetime.now(timezone.utc) - datetime.fromisoformat(hit["fetched_at"])
    return age.total_seconds() > RECHECK_SECONDS


def fetch_matches(object_id, locus_id, ra, dec, ask_antares=True):
    """The object's TNS matches: ANTARES's for the locus, else ALeRCE's TNS lookup at (ra, dec). ask_antares=False
    skips ANTARES when its payload already says it has none. Raises when the broker asked doesn't answer."""
    matches = antares.tns_matches(locus_id) if ask_antares and locus_id else []
    if not matches and ra is not None and dec is not None:
        matches = alerce.tns_matches(ra, dec, object_id)
    return matches


def _position(object_id):
    """(ra, dec) from the cached ANTARES payload, else the queue; (None, None) if neither has it."""
    a = db.cache_get(object_id, "antares")
    if a and (a["data"] or {}).get("ra") is not None:
        return a["data"]["ra"], a["data"]["dec"]
    q = db.get_queue_item(object_id)
    return (q["ra"], q["dec"]) if q else (None, None)


def summary(match):
    """What the analysis pages show of a match: name, TNS type, and the class it maps to."""
    klass, subclass = tns_class(match.get("type"))
    return {"name": match["name"], "type": match.get("type"), "klass": klass, "subclass": subclass,
            "sep": match.get("sep"), "discovered": match.get("discovered")}


def cached():
    """{object_id: best match} for every object with a cached TNS match."""
    out = {}
    for r in db.query("SELECT object_id, payload FROM cache WHERE kind = 'tns'"):
        m = best(json.loads(r["payload"]))
        if m:
            out[r["object_id"]] = m
    return out


# ---------- the TNS object list ----------

_lock = threading.Lock()
_state = {"running": False}


def status():
    return dict(_state)


def start(classified_only=True):
    """Build the list in the background, unless a build is going."""
    with _lock:
        if _state["running"]:
            return False
        _state.clear()
        _state.update(running=True, classified_only=classified_only, phase="listing", started_at=db.now())
    threading.Thread(target=_build, args=(classified_only,), daemon=True).start()
    return True


def _matches(loc):
    try:
        return antares.tns_matches(loc["locus_id"])
    except Exception:
        return None


def _fetch(object_id):
    """The cached ANTARES payload is all the similar page and the filter rules need to place an object;
    the rest (ALeRCE, crossmatch) is fetched when it is opened in the vetter."""
    try:
        assemble.load_antares(object_id)
        return True
    except Exception:
        return False


def _build(classified_only):
    from . import nightrun  # imports the filter rules, which this module doesn't otherwise need

    name = LIST_CLASSIFIED if classified_only else LIST_ALL
    try:
        filters = [{"exists": {"field": "properties.survey.lsst.dia_object_id"}}, {"term": {"catalogs": CATALOG}}]
        loci = nightrun._list(filters, nightrun._slices(filters))
        _state.update(phase="matching", listed=len(loci), checked=0)
        found, errors = [], 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for loc, matches in zip(loci, pool.map(_matches, loci)):
                _state["checked"] += 1
                if matches is None:
                    errors += 1
                    continue
                oid = str(loc["dia_object_id"])
                db.cache_put(oid, "tns", matches)
                m = best(matches)
                if m and (m.get("type") or not classified_only):
                    found.append((oid, loc, m))
        members = []
        for oid, loc, m in found:
            params = {"list": name, "entry": m["name"], "kind": "antares_tns", "tns_type": m.get("type"),
                      "es_query": filters, "classified_only": classified_only,
                      "unit": "object (LSST diaObject) ANTARES matched to a TNS public object"
                              + (" with a TNS classification" if classified_only else "")}
            members.append(((oid, loc["locus_id"], loc["ra"], loc["dec"], "object_list", params, loc), m["name"], "antares_tns", m.get("sep")))
        note = ("LSST objects ANTARES matched to a TNS public object" + (" that TNS has classified" if classified_only else "")
                + ". Built by the TNS button in the vetter's list dialog (tns.py).")
        added, queued = db.add_list_members(name, None, note, members) if members else (0, 0)
        _state.update(phase="fetching", list=name, found=len(members), added=added, queued=queued, match_errors=errors, fetched=0)
        need = [oid for oid, _, _ in found if db.cache_get(oid, "antares") is None]
        _state["to_fetch"] = len(need)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for ok in pool.map(_fetch, need):
                _state["fetched"] += ok
        _state.update(phase="done", finished_at=db.now())
    except Exception as e:
        _state.update(phase="error", error=f"{type(e).__name__}: {e}")
    finally:
        _state["running"] = False


def tns_for(object_id, locus_id):
    """Fetch and cache the object's TNS matches (ANTARES's, else ALeRCE's: fetch_matches); [] when it has none."""
    matches = fetch_matches(object_id, locus_id, *_position(object_id))
    db.cache_put(object_id, "tns", matches)
    return matches


def check_tns():
    """Re-check TNS for every object anyone labeled transient (primary class), and every labeled object whose
    ANTARES locus lists a TNS match (for the compare page's TNS source, tns.py)."""
    rows = db.query("SELECT q.object_id, q.antares_locus, MAX(l.klass = 'transient') transient "
                    "FROM queue q JOIN labels l USING (object_id) GROUP BY q.object_id")
    rows = [r for r in rows if r["transient"] or listed((db.cache_get(r["object_id"], "antares") or {}).get("data"))]
    errors = {}

    def one(r):
        try:
            return bool(tns_for(r["object_id"], r["antares_locus"]))
        except Exception as e:
            errors[r["object_id"]] = f"{type(e).__name__}: {e}"
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        matched = sum(pool.map(one, rows))
    return {"checked": len(rows) - len(errors), "matched": matched, "errors": errors, "checked_at": db.now()}


# ---------- TNS status of watched objects, and of a pasted list ----------

def status_of(object_id):
    """{tns: "matched" | "none" | None (never checked), tns_name, tns_type, tns_checked_at} for one object: its cached
    TNS matches, else whether its cached ANTARES payload listed a TNS match (then the name is unknown until checked).
    A cached "no match" from before ANTARES listed one counts as matched, as the vetter's banner does."""
    c = db.cache_get(object_id, "tns")
    a = db.cache_get(object_id, "antares")
    if c is not None and not stale(c, a and a["data"]):
        m = best(c["data"])
        return {"tns": "matched" if m else "none", "tns_name": m and m["name"], "tns_type": m and m.get("type"),
                "tns_checked_at": c["fetched_at"]}
    if a is None:
        return {"tns": None, "tns_name": None, "tns_type": None, "tns_checked_at": None}
    return {"tns": "matched" if listed(a["data"]) else "none", "tns_name": None, "tns_type": None, "tns_checked_at": a["fetched_at"]}


def check_objects(object_ids):
    """Ask ANTARES afresh for these queued objects' TNS matches and cache them; {object_id: error} for the ones it couldn't."""
    loci = {r["object_id"]: r["antares_locus"] for r in db.query(
        f"SELECT object_id, antares_locus FROM queue WHERE object_id IN ({','.join('?' * len(object_ids))})", object_ids)}
    errors = {}

    def one(oid):
        if not loci.get(oid):
            errors[oid] = "no ANTARES locus"
            return
        try:
            tns_for(oid, loci[oid])
        except Exception as e:
            errors[oid] = f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(one, object_ids))
    return errors


MAX_LOOKUP = 500
LOCUS_IN_TEXT = re.compile(r"ANT\d{4}[a-z0-9]+")
NUMBERING = re.compile(r"^\s*\d+[.)]\s+")


def _lookup_entry(line):
    """A pasted line as (parsed entry, note): a locus ID anywhere in it (an ANTARES URL, say) is the object and the
    rest of the line is the note; otherwise the line, less any "12." numbering, is read as a list line (lists.parse)."""
    if m := LOCUS_IN_TEXT.search(line):
        note = re.sub(r"https?://\S*|ANT\d{4}[a-z0-9]+", " ", NUMBERING.sub("", line))
        return {"entry": m[0], "kind": "locus", "id": m[0]}, " ".join(note.split()).strip(" -–:,")
    return lists.parse(NUMBERING.sub("", line)), ""


def _lookup_one(i, line):
    e, note = _lookup_entry(line)
    out = {"line": i, "entry": e["entry"], "note": note, "locus_id": None, "object_id": None, "ra": None, "dec": None,
           "matches": [], "error": None}
    try:
        loc = lists.resolve(e, lists.DEFAULT_RADIUS_ARCSEC)["loc"]
        out.update(locus_id=loc["locus_id"], object_id=loc["dia_object_id"] and str(loc["dia_object_id"]), ra=loc["ra"], dec=loc["dec"])
        if not loc["locus_id"]:
            raise LookupError("ANTARES's search is failing, so its TNS match can't be read")
        out["matches"] = fetch_matches(out["object_id"], loc["locus_id"], loc["ra"], loc["dec"])
        if out["object_id"] and db.get_queue_item(out["object_id"]):
            db.cache_put(out["object_id"], "tns", out["matches"])
    except LookupError as err:
        out["error"] = str(err)
    except Exception as err:
        out["error"] = f"lookup failed ({type(err).__name__})"
    return out


def lookup(text):
    """Every object named in text (ANTARES locus URLs or IDs anywhere in a line, or any list line lists.py reads)
    with the TNS objects ANTARES matched it to, in order. Nothing is stored, except refreshing the TNS match
    cached for objects already in the queue."""
    lines = [l for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
    if len(lines) > MAX_LOOKUP:
        raise ValueError(f"at most {MAX_LOOKUP} lines at a time")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = list(pool.map(_lookup_one, range(1, len(lines) + 1), lines))
    for r in rows:
        m = best(r["matches"])
        r.update(tns="matched" if m else (None if r["error"] else "none"), tns_name=m and m["name"], tns_type=m and m.get("type"),
                 tns_discovered=m and m.get("discovered"), tns_reported=m and m.get("reported"),
                 tns_reporting_group=m and m.get("reporting_group"), tns_sep=m and m.get("sep"), n_tns=len(r.pop("matches")))
    return {"objects": rows, "checked_at": db.now()}
