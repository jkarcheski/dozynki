"""Fetch (with caching) everything about one object and split it into
evidence (always shown) and broker opinions (hidden until a blind label exists).
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import archival, config, crossmatch, db, euclid, switches
from .brokers import alerce, antares, babamul_client, fink, lasair, salt, seldon, yse

# Per-point fields that are classifier / ML outputs rather than measurements.
OPINION_POINT_FIELDS = {"reliability", "rb", "drb"}

_inflight = {}
_inflight_lock = threading.Lock()


def _cached(object_id, kind, fetch, refresh=False):
    if not refresh:
        hit = db.cache_get(object_id, kind)
        if hit is not None:
            return hit
    db.cache_put(object_id, kind, fetch())
    return db.cache_get(object_id, kind)


def _light_curve(item):
    """ANTARES's locus; for a ZTF object whose locus can't be found (ANTARES's search down), ALeRCE's light curve."""
    if item["antares_locus"]:
        return antares.get_locus(item["antares_locus"])
    if not antares.is_ztf_object(item["object_id"]):
        return antares.get_locus(antares.locus_for_dia_object(item["object_id"])["locus_id"])
    try:
        loc = antares.locus_for_ztf_object(item["object_id"])
    except requests.RequestException:
        loc = None
    return antares.get_locus(loc["locus_id"]) if loc else alerce.ztf_payload(item["object_id"])


def _alerce(object_id, ant):
    lsst_id = None if antares.is_ztf_object(object_id) else object_id
    return alerce.fetch(lsst_id, ant.get("ztf_object_id"))


def _fink(object_id):
    return fink.fetch(None if antares.is_ztf_object(object_id) else object_id)


def _fetch_antares(item):
    data = _light_curve(item)
    data["thumbs"] = {}
    for survey in ("lsst", "ztf"):
        dets = [p for p in data["points"] if p["survey"] == survey and p["kind"] == "detection"]
        if dets:
            latest = max(dets, key=lambda p: p["mjd"])
            try:
                data["thumbs"][latest["alert_id"]] = antares.thumbnails(latest["alert_id"])
            except Exception:
                pass
    return data


def load(object_id, refresh=False, off=frozenset()):
    """Fetch all sources for an object except those in off (a labeler's switches.off); concurrent callers share
    one fetch, so one waiting on another's may find a source it wants still missing until its next load."""
    with _inflight_lock:
        ev = _inflight.get(object_id)
        owner = ev is None
        if owner:
            ev = _inflight[object_id] = threading.Event()
    if not owner:
        ev.wait(timeout=180)
        return _gather(object_id)
    try:
        item = db.get_queue_item(object_id)
        ant = _cached(object_id, "antares", lambda: _fetch_antares(item), refresh)["data"]
        if any(p["kind"] == "detection" and "ra" not in p for p in ant["points"]):
            # cached before per-alert positions were kept: fetch them separately so the
            # rest of the evidence the object was labeled with stays as it was
            _cached(object_id, "positions", lambda: antares.alert_positions(ant["locus_id"]))
        fetches = {
            "alerce": lambda: _cached(object_id, "alerce", lambda: _alerce(object_id, ant), refresh),
            "fink": lambda: _cached(object_id, "fink", lambda: _fink(object_id), refresh),
            "babamul": lambda: _cached(object_id, "babamul", lambda: babamul_client.fetch(object_id), refresh),
            "xmatch": lambda: _xmatch(object_id, ant, off & switches.CATALOGS, refresh),
            "euclid": lambda: _euclid(object_id, ant, refresh),
        }  # the archival search and SELDON run only when asked for (load_archival, load_seldon)
        with ThreadPoolExecutor(max_workers=len(fetches)) as pool:
            for j in [pool.submit(fetch) for kind, fetch in fetches.items() if kind not in off]:
                j.result()
    finally:
        with _inflight_lock:
            _inflight.pop(object_id, None)
        ev.set()
    return _gather(object_id)


def _euclid(object_id, ant, refresh):
    """Euclid DR1 and the strong-lens list at the position (euclid.lookup, which never raises). A lookup the
    archive failed is tried again once the failure is older than euclid.DOWN_SECONDS."""
    hit = db.cache_get(object_id, "euclid")
    if hit and not refresh and hit["data"].get("error"):
        age = datetime.now(timezone.utc) - datetime.fromisoformat(hit["fetched_at"])
        refresh = age.total_seconds() > euclid.DOWN_SECONDS
    return _cached(object_id, "euclid", lambda: euclid.lookup(ant["ra"], ant["dec"]), refresh)


def _xmatch(object_id, ant, skip, refresh):
    """The object's shared crossmatch without the catalogs in skip. Catalogs an earlier load skipped (switched
    off for whoever loaded it) are filled in now unless skip has them too, as long as nobody has labeled the
    object: like "Retry failed catalogs", a labeled object's crossmatch stays the evidence it was labeled with.
    A labeled object's trimmed crossmatch (slim) gets its Legacy Survey list looked up again, for the vetter."""
    hit = _cached(object_id, "xmatch", lambda: crossmatch.run(ant["ra"], ant["dec"], skip=skip), refresh)
    if hit["data"].get("ls_trimmed") and "legacy_survey" not in skip:
        filled = crossmatch.fill_trimmed(hit["data"])
        if not filled.get("ls_trimmed"):
            db.cache_rewrite(object_id, "xmatch", filled)
        return
    wanted = crossmatch.switched_off(hit["data"]) - skip
    if wanted and not _labeled(object_id):
        db.cache_put(object_id, "xmatch", crossmatch.fill_missing(hit["data"], wanted))


def _labeled(object_id):
    return bool(db.query("SELECT 1 FROM labels WHERE object_id = ? LIMIT 1", (object_id,)))


def load_archival(object_id, refresh=False):
    """The archival search for the vetter, which asks for it ("Load archival"): its points, from the cache or
    searched now. They're cached while nobody has labeled the object; once someone has, only the per-band
    summary is kept (archival.summarize) and the points are just returned."""
    hit = db.cache_get(object_id, "archival")
    if hit and "points" in hit["data"] and not refresh and not _archival_failed(object_id):
        return hit["data"]
    ant = db.cache_get(object_id, "antares")["data"]
    data = archival.run(ant["ra"], ant["dec"])
    db.cache_put(object_id, "archival", archival.summarize(data) if _labeled(object_id) else data)
    return data


def slim(object_id, search_archival=True):
    """After a label: drop what can be looked up again. The crossmatch loses its Legacy Survey list but keeps the
    best host for the rules (crossmatch.trim; the chosen host is in the label), and the archival search keeps
    only its per-band numbers (archival.summarize), searched now if it never was (search_archival), so the
    archival rules can still judge the object. fetched_at stays: the cache holds the same fetch, smaller."""
    xm = db.cache_get(object_id, "xmatch")
    if xm and not xm["data"].get("ls_trimmed") and xm["data"].get("legacy_survey") is not None:
        db.cache_rewrite(object_id, "xmatch", crossmatch.trim(xm["data"]))
    arch = db.cache_get(object_id, "archival")
    if arch and "points" in arch["data"]:
        db.cache_rewrite(object_id, "archival", archival.summarize(arch["data"]))
    elif search_archival and (arch is None or _archival_failed(object_id)):
        ant = (db.cache_get(object_id, "antares") or {}).get("data")
        if ant:
            db.cache_put(object_id, "archival", archival.summarize(archival.run(ant["ra"], ant["dec"])))


def slim_in_background(object_id, search_archival=True):
    def run():
        try:
            slim(object_id, search_archival)
        except Exception as e:
            print(f"[slim] {object_id}: {type(e).__name__}: {e}")
    threading.Thread(target=run, daemon=True).start()


def slim_labeled(days):
    """slim() every labeled object whose crossmatch or archival search still has its full lists, without searching
    anything: at once if they were fetched before its latest label (labeled before slim existed), else once they're
    more than days old (looked up again when the object was reopened in the vetter)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = db.query("SELECT DISTINCT c.object_id FROM cache c JOIN (SELECT object_id, MAX(created_at) labeled_at "
                    "FROM labels GROUP BY object_id) l USING (object_id) "
                    "WHERE c.kind IN ('xmatch', 'archival') AND (c.fetched_at < l.labeled_at OR c.fetched_at < ?) "
                    "AND (json_extract(c.payload, '$.legacy_survey') IS NOT NULL OR json_type(c.payload, '$.points') = 'array')",
                    (cutoff,))
    for r in rows:
        slim(r["object_id"], search_archival=False)
    return len(rows)


def compact_hosts():
    """Rewrite crossmatches cached before host_ids with their host candidates as ids (crossmatch.compact)."""
    rows = db.query("SELECT object_id FROM cache WHERE kind = 'xmatch' AND json_type(payload, '$.host_candidates') = 'array' "
                    "AND json_type(payload, '$.legacy_survey') = 'array'")
    n = 0
    for r in rows:
        xm = db.cache_get(r["object_id"], "xmatch")["data"]
        small = crossmatch.compact(xm)
        if small is not xm:
            db.cache_rewrite(r["object_id"], "xmatch", small)
            n += 1
    return n


def _archival_failed(object_id):
    """A cached archival search with a survey that failed (e.g. IRSA down), long enough ago to try it again:
    not on every open, which would make even a cached object wait on the broken survey each time."""
    hit = db.cache_get(object_id, "archival")
    if hit is None or not hit["data"]["errors"]:
        return False
    age = datetime.now(timezone.utc) - datetime.fromisoformat(hit["fetched_at"])
    return age.total_seconds() > archival.DOWN_SECONDS


def tns_matches(object_id, ant):
    """The object's TNS matches, nearest first: its cached TNS match, fetched (and cached, as tns.tns_for does)
    when none is cached, or "none" was cached before ANTARES listed one or long enough ago to ask again (tns.stale).
    ANTARES is asked only when its payload lists a match; otherwise ALeRCE's TNS lookup is (tns.fetch_matches).
    If ALeRCE doesn't answer, what is cached stands, and it is asked again on the next open."""
    from .tns import fetch_matches, listed, stale  # tns imports this module
    hit = db.cache_get(object_id, "tns")
    if stale(hit, ant):
        try:
            db.cache_put(object_id, "tns", fetch_matches(object_id, ant["locus_id"], ant.get("ra"), ant.get("dec"),
                                                         ask_antares=listed(ant)))
            hit = db.cache_get(object_id, "tns")
        except Exception:
            if listed(ant):
                raise  # ANTARES didn't answer (app._opinions says so)
    return sorted(hit["data"] if hit else [], key=lambda m: m["sep"] if m.get("sep") is not None else 99)


def _tns_names(object_id, ant):
    return [m["name"] for m in tns_matches(object_id, ant)]


def with_yse(object_id, raw, labeler, refresh=False):
    """raw plus labeler's own YSE PZ match ("yse"), fetched with their login and cached under their name."""
    login = yse.login_for(labeler)
    if not login:
        return raw | {"yse": {"data": {"enabled": False}, "fetched_at": None}}
    ant = raw["antares"]["data"]
    fetch = lambda: yse.fetch(ant["ra"], ant["dec"], login, _tns_names(object_id, ant))
    return raw | {"yse": _cached(object_id, yse.cache_kind(labeler), fetch, refresh)}


SELDON_RETRY_SECONDS = 1800  # a failed SELDON run is tried again after this long


def seldon_kind(labeler, version=None):
    """SELDON's fits are cached per model version (config.SELDON_VERSION), so fits by different models sit side by
    side, and per labeler: they include the labeler's own YSE PZ photometry."""
    return f"seldon@{version or config.SELDON_VERSION}:{labeler}"


def seldon_versions():
    """{version: number of objects with its fits cached}, every SELDON version any labeler has fits from."""
    return {r["version"]: r["n"] for r in db.query(
        "SELECT substr(kind, 8, instr(kind, ':') - 8) AS version, COUNT(DISTINCT object_id) AS n FROM cache "
        "WHERE kind LIKE 'seldon@%' GROUP BY version ORDER BY version")}


def _seldon_curves(raw, window=None):
    """{source: points} SELDON is given (brokers/seldon.light_curves), from raw's ANTARES, Babamul and YSE PZ;
    with a window [mjd_min, mjd_max], only the points in it."""
    data = lambda kind: (raw.get(kind) or {}).get("data") or {}
    yse_data = data("yse")
    curves = seldon.light_curves(data("antares").get("points"), data("babamul"),
                                 None if yse_data.get("off") else yse_data.get("photometry"))
    if not window:
        return curves
    lo, hi = window
    return {source: [p for p in points if lo <= p["mjd"] <= hi] for source, points in curves.items()}


SELDON_KEEP_WINDOW = object()  # load_seldon: fit the range the cached fits were made on


def _seldon_raw(object_id, labeler):
    raw = {kind: db.cache_get(object_id, kind) for kind in ("antares", "babamul")}
    if "yse" not in switches.off(labeler):
        raw["yse"] = db.cache_get(object_id, yse.cache_kind(labeler))
    return raw


def load_seldon(object_id, labeler, refresh=False, window=SELDON_KEEP_WINDOW):
    """SELDON's fits for the vetter, which asks for them ("Fit SELDON"): one per source and one of all together,
    each from the cache unless its light curve has changed since, it failed a while ago, or on refresh. About 6 s
    when the model isn't loaded yet, then under a second a fit (longer for hundreds of points).

    window: [mjd_min, mjd_max] to fit only the points in that range (say, the main peak, leaving out early points
    the labeler doesn't trust), None for the whole light curve; by default the range the cached fits used."""
    if not config.SELDON_ENABLED:
        return {"enabled": False}
    kind = seldon_kind(labeler)
    hit = db.cache_get(object_id, kind)
    old_window = hit["data"].get("window") if hit else None
    window = old_window if window is SELDON_KEEP_WINDOW else (list(window) if window else None)
    fits = dict(hit["data"].get("fits") or {}) if hit and window == old_window else {}
    changed = hit is None or window != old_window
    for source, points in _seldon_curves(_seldon_raw(object_id, labeler), window).items():
        old = fits.get(source)
        if refresh or not old or _seldon_outdated(old, points) or _seldon_failed(old, hit):
            fits[source] = seldon.fit(points)
            changed = True
    data = {"enabled": True, "version": config.SELDON_VERSION, "weights": Path(config.SELDON_WEIGHTS).name, "window": window,
            "fits": fits}
    if changed:
        db.cache_put(object_id, kind, data)
    return data


def _seldon_outdated(fit, points):
    """A fit made on a light curve that has grown since, or by an older SELDON adapter: before fits had
    uncertainty bands, a redshift, and every point of a light curve longer than 256 (older fits averaged them per night)."""
    result = fit.get("result") or {}
    curves = result.get("curves") or {}
    return (fit.get("input") != seldon.signature(points)
            or bool(curves) and ("n_given" not in result or result.get("reduced")  # "reduced": null was every point
                                 or any("lo" not in c for c in curves.values())))


def _seldon_failed(fit, hit):
    if not fit.get("errors", {}).get("model"):
        return False
    age = datetime.now(timezone.utc) - datetime.fromisoformat(hit["fetched_at"])
    return age.total_seconds() > SELDON_RETRY_SECONDS


def _seldon_opinion(raw):
    """The labeler's cached SELDON fits, None if they haven't asked for any yet; each marked stale when its light
    curve has grown since (a new alert, Babamul's forced photometry or YSE PZ's arriving)."""
    data = (raw.get("seldon") or {}).get("data")
    if not data or data.get("off") or not data.get("enabled"):
        return data
    curves = _seldon_curves(raw, data.get("window"))

    def shown(source, fit):
        points = curves.get(source, [])
        stale = _seldon_outdated(fit, points)
        quality = fit.get("quality")
        if quality is None and not stale and (fit.get("result") or {}).get("curves"):
            quality = seldon.fit_quality(points, fit["result"])  # a fit made before fits were graded
        return fit | {"stale": stale, "quality": quality, "grade": seldon.fit_grade(quality)}

    return data | {"sources": seldon.SOURCES,
                   "fits": {source: shown(source, fit) for source, fit in (data.get("fits") or {}).items()}}


def grade_seldon_fits():
    """Add fit_quality to every cached SELDON fit made before fits were graded, from the points it was given (the
    labeler's light curve as cached now, if it hasn't grown since; a fit whose light curve has is left to be
    refitted). Returns how many fits were graded."""
    n = 0
    for r in db.query("SELECT object_id, kind FROM cache WHERE kind LIKE 'seldon@%'"):
        hit = db.cache_get(r["object_id"], r["kind"])
        data = hit["data"]
        fits = data.get("fits") or {}
        todo = [k for k, f in fits.items() if "quality" not in f and (f.get("result") or {}).get("curves")]
        if not todo:
            continue
        labeler = r["kind"].split(":", 1)[1]
        curves = _seldon_curves(_seldon_raw(r["object_id"], labeler), data.get("window"))
        for k in todo:
            points = curves.get(k, [])
            if not _seldon_outdated(fits[k], points):
                fits[k]["quality"] = seldon.fit_quality(points, fits[k]["result"])
                n += 1
        db.cache_rewrite(r["object_id"], r["kind"], data)
    return n


def seldon_opinion(object_id, labeler):
    """What the vetter shows of labeler's SELDON fits now."""
    raw = _seldon_raw(object_id, labeler) | {"seldon": db.cache_get(object_id, seldon_kind(labeler))}
    return _seldon_opinion(raw)


def salt_kind(labeler):
    """SALT fits are cached per labeler, like SELDON's: they include the labeler's own YSE PZ photometry."""
    return f"salt:{labeler}"


def _tns_redshift(hit):
    """TNS's redshift of the object's match, from its cached TNS matches (hit), if TNS has one."""
    from .tns import best  # tns imports this module
    z = (best(hit["data"]) or {}).get("redshift") if hit else None
    try:
        return float(z) if z not in (None, "") and float(z) > 0 else None
    except (TypeError, ValueError):
        return None


def _salt_points(raw):
    return _seldon_curves(raw)["all"]


def load_salt(object_id, labeler, refresh=False):
    """A SALT3 fit for the vetter, which asks for it ("Fit SALT"), of the points SELDON's "all together" fit gets,
    at TNS's redshift when it has one. From the cache unless the light curve or TNS's redshift changed, or refresh."""
    kind = salt_kind(labeler)
    hit = db.cache_get(object_id, kind)
    points, z = _salt_points(_seldon_raw(object_id, labeler)), _tns_redshift(db.cache_get(object_id, "tns"))
    old = hit["data"] if hit else None
    if refresh or not old or _salt_outdated(old, points, z):
        old = {"enabled": True, "model": salt.MODEL, "tns_redshift": z, "fit": salt.fit(points, z)}
        db.cache_put(object_id, kind, old)
    return old


def _salt_outdated(data, points, z):
    return data["fit"].get("input") != salt.signature(points) or data.get("tns_redshift") != z


def _salt_opinion(raw):
    """The labeler's cached SALT fit, None if they haven't asked for one; stale when its light curve has grown or
    TNS's redshift changed (raw's "tns_hit": the cached TNS matches)."""
    data = (raw.get("salt") or {}).get("data")
    if not data or data.get("off"):
        return data
    return data | {"stale": _salt_outdated(data, _salt_points(raw), _tns_redshift(raw.get("tns_hit")))}


def salt_opinion(object_id, labeler):
    """What the vetter shows of labeler's SALT fit now."""
    raw = _seldon_raw(object_id, labeler) | {"salt": db.cache_get(object_id, salt_kind(labeler)),
                                             "tns_hit": db.cache_get(object_id, "tns")}
    return _salt_opinion(raw)


LASAIR_RETRY_SECONDS = 1800  # a failed or throttled Lasair fetch is tried again after this long


def with_lasair(object_id, raw, labeler, refresh=False):
    """raw plus Lasair's Sherlock classification ("lasair"), one cache entry per object whoever fetched it.
    Fetched with labeler's token when there's none yet, it failed a while ago, or refresh; without a token,
    whatever is cached, else {"enabled": False}. A rejected token's error is shown to its owner, not cached."""
    hit = db.cache_get(object_id, "lasair")
    token = lasair.token_for(labeler)
    if token and (refresh or hit is None or _lasair_failed(hit)):
        new = lasair.fetch(None if antares.is_ztf_object(object_id) else object_id, token)
        if new["errors"].get("login"):
            return raw | {"lasair": {"data": new, "fetched_at": None}}
        if new["lsst"] or hit is None or hit["data"]["errors"]:
            db.cache_put(object_id, "lasair", new)
            hit = db.cache_get(object_id, "lasair")
    return raw | {"lasair": hit or {"data": {"enabled": False}, "fetched_at": None}}


def _lasair_failed(hit):
    if not hit["data"]["errors"]:
        return False
    age = datetime.now(timezone.utc) - datetime.fromisoformat(hit["fetched_at"])
    return age.total_seconds() > LASAIR_RETRY_SECONDS


def with_profile(object_id, raw, labeler, refresh=False):
    """raw plus what labeler's own logins fetch, YSE PZ and Lasair, unless they switched it off."""
    off = switches.off(labeler)
    raw = raw | {"seldon": db.cache_get(object_id, seldon_kind(labeler)),  # only ever run when asked (load_seldon)
                 "salt": db.cache_get(object_id, salt_kind(labeler)),  # and load_salt
                 "tns_hit": db.cache_get(object_id, "tns")}
    if "yse" not in off:
        raw = with_yse(object_id, raw, labeler, refresh)
    return raw if "lasair" in off else with_lasair(object_id, raw, labeler, refresh)


def load_antares(object_id):
    """Only the ANTARES payload (light curve, cutouts, catalogs), cached as load() caches it."""
    item = db.get_queue_item(object_id)
    return _cached(object_id, "antares", lambda: _fetch_antares(item))["data"]


# what load() fetches after ANTARES, as the vetter names them while they're still coming
SLOW = {"alerce": "ALeRCE", "fink": "Fink", "babamul": "Babamul", "xmatch": "crossmatch",
        "euclid": "Euclid"}


def missing(object_id, raw, off):
    """The kinds load() would still fetch for raw (from _gather), given what the labeler switched off."""
    return [kind for kind in SLOW if raw[kind] is None and kind not in off]


def quick(object_id, labeler):
    """What the vetter can show at once: the ANTARES light curve and cutouts (fetched if need be) and whatever
    else is already cached, plus the names of what isn't yet; load() and with_profile() fetch the rest."""
    load_antares(object_id)
    off = switches.off(labeler)
    raw = _gather(object_id)
    raw["seldon"] = db.cache_get(object_id, seldon_kind(labeler))
    raw["salt"] = db.cache_get(object_id, salt_kind(labeler))
    raw["tns_hit"] = db.cache_get(object_id, "tns")
    raw["yse"] = (db.cache_get(object_id, yse.cache_kind(labeler)) if yse.login_for(labeler)
                  else {"data": {"enabled": False}, "fetched_at": None})
    raw["lasair"] = db.cache_get(object_id, "lasair") or (None if lasair.token_for(labeler)
                                                          else {"data": {"enabled": False}, "fetched_at": None})
    pending = ([SLOW[kind] for kind in missing(object_id, raw, off)]
               + (["YSE PZ"] if raw["yse"] is None and "yse" not in off else [])
               + (["Lasair"] if raw["lasair"] is None and "lasair" not in off else [])
               + (["Legacy Survey"] if ((raw["xmatch"] or {}).get("data") or {}).get("ls_trimmed")
                  and "legacy_survey" not in off else []))
    return raw, pending


def _gather(object_id):
    return {kind: db.cache_get(object_id, kind)
            for kind in ("antares", "alerce", "fink", "lasair", "babamul", "xmatch", "archival", "skybot",
                         "positions", "euclid")}


def fill_missing_xmatch(object_id):
    """Retry the catalogs that failed in an object's cached crossmatch. Returns the
    catalogs that came back; the cache is rewritten only when at least one did."""
    old = db.cache_get(object_id, "xmatch")["data"]
    new = crossmatch.fill_missing(old)
    filled = sorted(set(old["errors"]) - set(new["errors"]))
    if filled:
        db.cache_put(object_id, "xmatch", new)
    return filled


def rerun_xmatch(object_id, radius, skip=frozenset()):
    ant = db.cache_get(object_id, "antares")["data"]
    return _cached(object_id, "xmatch", lambda: crossmatch.run(ant["ra"], ant["dec"], radius, skip), refresh=True)


def skybot(object_id, refresh=False):
    ant = db.cache_get(object_id, "antares")["data"]
    mjds = [p["mjd"] for p in ant["points"] if p["kind"] == "detection"]
    return _cached(object_id, "skybot", lambda: crossmatch.run_skybot(ant["ra"], ant["dec"], mjds), refresh)


_prefetch_pool = ThreadPoolExecutor(max_workers=4)
_prefetching = set()


def prefetch(object_ids, labeler=None):
    """Load objects in the background, several at once and nearest first, so the
    next ones are cached before the vetter gets to them (with labeler's YSE PZ match, if given)."""
    for oid in object_ids:
        with _inflight_lock:
            if oid in _prefetching:
                continue
            _prefetching.add(oid)
        _prefetch_pool.submit(_prefetch_one, oid, labeler)


def load_everything(object_id, labeler=None):
    """load() and labeler's own sources (YSE PZ, Lasair) side by side: those two need only the ANTARES payload,
    so they don't wait behind the slowest of the rest (often IRSA's archival search)."""
    off = switches.off(labeler)
    if not labeler:
        return load(object_id, off=off)
    load_antares(object_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        profile = pool.submit(with_profile, object_id, _gather(object_id), labeler)
        rest = pool.submit(load, object_id, off=off)
        profile.result()
        return rest.result()


def _prefetch_one(object_id, labeler):
    try:
        load_everything(object_id, labeler)
    except Exception:
        pass
    finally:
        with _inflight_lock:
            _prefetching.discard(object_id)


_loading = set()  # objects load_in_background is loading


def load_in_background(object_id, labeler=None):
    """load() (and labeler's YSE PZ match) for the object on screen, in a thread of its own rather than
    queued behind the prefetches of the next ones; each source is cached as it lands, for quick() to show."""
    with _inflight_lock:
        if object_id in _loading:
            return
        _loading.add(object_id)

    def run():
        try:
            load_everything(object_id, labeler)
        except Exception:
            pass
        finally:
            with _inflight_lock:
                _loading.discard(object_id)

    threading.Thread(target=run, daemon=True).start()


def loading(object_id):
    with _inflight_lock:
        return object_id in _loading


ZTF_NR_MAX_ARCSEC = 1.5  # reference source must be this close for ref + diff to mean "total flux"


def _with_ztf_total_mag(p):
    """Approximate ZTF total (science) mag as reference flux + signed difference flux.

    Only when the nearest reference-image source is the object itself
    (distnr small); otherwise the reference flux belongs to something else.
    """
    if p.get("survey") != "ztf" or p.get("kind") != "detection" or p.get("sci_mag") is not None:
        return p
    magnr, distnr, diff = p.get("magnr"), p.get("distnr"), p.get("diff_flux")
    if magnr is None or diff is None or distnr is None or not 0 <= distnr <= ZTF_NR_MAX_ARCSEC:
        return p
    total = antares._mag_to_flux(magnr) + diff
    p["sci_mag"] = antares._flux_to_mag(total)
    err = p.get("diff_flux_err")
    p["sci_mag_err"] = 1.0857 * err / total if err and total > 0 else None
    p["sci_mag_approx"] = True
    return p


def refresh_brokers(object_id, labeler=None):
    """Re-fetch broker data (not the crossmatch) after new alerts arrive, except brokers labeler switched off;
    YSE PZ's only for labeler."""
    item = db.get_queue_item(object_id)
    ant = _cached(object_id, "antares", lambda: _fetch_antares(item), refresh=True)["data"]
    off = switches.off(labeler)
    if "alerce" not in off:
        _cached(object_id, "alerce", lambda: _alerce(object_id, ant), refresh=True)
    if "fink" not in off:
        _cached(object_id, "fink", lambda: _fink(object_id), refresh=True)
    if "babamul" not in off:
        _cached(object_id, "babamul", lambda: babamul_client.fetch(object_id), refresh=True)
    if labeler:
        with_profile(object_id, _gather(object_id), labeler, refresh=True)
    return ant


def evidence(object_id, raw):
    ant = raw["antares"]["data"]
    bab = (raw["babamul"] or {}).get("data") or {}
    positions = (raw.get("positions") or {}).get("data") or {}
    points = [
        _with_ztf_total_mag({**positions.get(p.get("alert_id"), {}), **{k: v for k, v in p.items() if k not in OPINION_POINT_FIELDS}})
        for p in ant["points"]
    ]
    points += bab.get("forced_phot") or []
    lsst_ss = sorted({p["ss_object_id"] for p in points if p.get("ss_object_id")})
    ztf_ss = sorted({p["ss_name"] for p in points if p.get("ss_name")})
    return {
        "object_id": object_id,
        "locus_id": ant["locus_id"],
        "ra": ant["ra"],
        "dec": ant["dec"],
        "ztf_object_id": ant.get("ztf_object_id"),
        "points": points,
        "thumbs": ant.get("thumbs", {}),
        "sso_associations": {"lsst_ssObjectId": lsst_ss, "ztf_ssnamenr": ztf_ss},
        "xmatch": (raw["xmatch"] or {}).get("data"),
        "skybot": (raw.get("skybot") or {}).get("data"),
        "babamul_enabled": bool(bab.get("enabled")),
        # measurements of YSE PZ's nearest transient; its name, status and class are opinions
        "yse_photometry": yse.with_fluxes(((raw.get("yse") or {}).get("data") or {}).get("photometry") or [],
                                          [p for p in points if p.get("survey") == "lsst" and p.get("kind") == "detection"]),
        # whether HST, JWST, Chandra, Spitzer have imaged the position, as YSE PZ recorded it: facts, not opinions
        "yse_archives": yse.archives(((raw.get("yse") or {}).get("data") or {}).get("header")),
        "yse_url": ((raw.get("yse") or {}).get("data") or {}).get("url"),  # the labeler's YSE PZ page for it, if any
        # ZTF data releases and Pan-STARRS1 DR2 at the position (archival.py): total magnitudes
        # (searched only when asked for: "not_searched" until then; after a label only "summary" numbers per band)
        "archival": (raw.get("archival") or {}).get("data") or {"points": [], "errors": {}, "not_searched": True},
        # Euclid DR1 sources near the position, with photo-z and NISP redshifts, and strong lenses (euclid.py)
        "euclid": (raw.get("euclid") or {}).get("data"),
        "fetched_at": {k: (v or {}).get("fetched_at") for k, v in raw.items()},
    }


def opinions(raw):
    ant = raw["antares"]["data"]
    bab = (raw["babamul"] or {}).get("data") or {}
    lsst_rel = [p.get("reliability") for p in ant["points"] if p["survey"] == "lsst" and p.get("reliability") is not None]
    ztf_drb = [p.get("drb") for p in ant["points"] if p["survey"] == "ztf" and p.get("drb") is not None]
    return {
        "reliability": {
            "lsst_per_alert": lsst_rel,
            "lsst_mean": sum(lsst_rel) / len(lsst_rel) if lsst_rel else None,
            "ztf_drb_per_alert": ztf_drb,
            "ztf_drb_mean": sum(ztf_drb) / len(ztf_drb) if ztf_drb else None,
        },
        "alerce": (raw["alerce"] or {}).get("data"),
        "fink": (raw.get("fink") or {}).get("data"),
        "antares": {"tags": ant.get("tags"), "catalogs": ant.get("catalogs"), "catalog_matches": ant.get("catalog_matches")},
        "babamul": {k: bab.get(k) for k in ("enabled", "off", "found", "properties", "reliability", "cross_matches", "errors")}
        | {"ztf_match": {k: v for k, v in (bab.get("ztf_match") or {}).items() if k != "forced_phot"} or None},
        "yse": _yse_opinion((raw.get("yse") or {}).get("data") or {}),
        "lasair": (raw.get("lasair") or {}).get("data"),
        "seldon": _seldon_opinion(raw),
        "salt": _salt_opinion(raw),
    }


def _yse_opinion(y):
    """YSE PZ's nearest match, with the header fields the vetter shows (its photometry is evidence)."""
    header = y.get("header") or {}
    return {k: y.get(k) for k in ("enabled", "off", "found", "matches", "tns_names", "url", "errors")} | {
        "fields": {k: header[k] for k in yse.HEADER_FIELDS if header.get(k) not in (None, "", "None", "[]")}}


def snapshot(ev, late=()):
    """What a label records of the evidence it was made on. late: the kinds that hadn't arrived when it was committed;
    the counts leave them out, and their fetch times are filled in once they arrive (app._finish_label)."""
    dets = [p for p in ev["points"] if p["kind"] == "detection"]
    return {
        "n_lsst_det": sum(p["survey"] == "lsst" for p in dets),
        "n_ztf_det": sum(p["survey"] == "ztf" for p in dets),
        "n_forced": sum(p["kind"] == "forced" for p in ev["points"]),
        "first_mjd": min((p["mjd"] for p in dets), default=None),
        "last_mjd": max((p["mjd"] for p in dets), default=None),
        "fetched_at": ev["fetched_at"],
        "late": list(late),
    }
