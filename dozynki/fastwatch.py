"""Fast-transient watch: while Rubin is observing, every 30 minutes, look for young, fast-rising LSST objects
and post each new one to the labeler's Slack channel.

An object is a fast riser for a labeler when (thresholds are the labeler's, in daily_settings; see daily.DEFAULTS):
  young      its first alert (LSST or ZTF) came within fast_young_days of now
  fast rise  it brightened by at least fast_min_rate mag/day between two good detections (mag_err < 0.2) in one
             band of one survey at least half a day apart (rejection._rise, as the not_fast_rise rule)
and it doesn't look like an artifact or an asteroid: no solar-system association, and at most half its
detections are negative difference flux. Nothing here reads labels or broker classifications.

Each check lists, from ANTARES, the LSST objects that alerted in the last LOOKBACK_HOURS, are young enough for some
labeler and have two detections at least MIN_GAP_DAYS apart (needed for a rate), then fetches each one's light curve
(again only when it has new alerts). An object is posted to a labeler once (fast_alerts) and put on their object
list "Fast transients · <labeler>" to vet. Alerts go only to Slack: an email address or phone number would be
private information to keep. "Observing" is the Sun below SUN_LIMIT_DEG at Cerro Pachón, so weather and
engineering nights still get checked, and simply find nothing new.

`python -m dozynki.fastwatch` runs one check now, whatever the time of day.
"""

import argparse
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import daily, db, lists, nightrun, rejection, slack
from .brokers import antares
from .config import LABELER

EVERY = 30 * 60           # seconds between checks while it's dark at Rubin
LOOKBACK_HOURS = 2.0      # an object counts when its newest alert is this recent (overlaps checks: alerts arrive late)
MIN_GAP_DAYS = 0.5        # rejection._rise compares detections at least this far apart
MAX_FETCH = 1500          # light curves fetched in one check at most, newest alerts first
WORKERS = 8
SUN_LIMIT_DEG = -12.0     # Rubin observes from nautical twilight
RUBIN_LAT, RUBIN_LON = -30.2446, -70.7494  # Cerro Pachón, degrees (east positive)
MJD_UNIX_EPOCH = 40587.0
SLACK_MAX_OBJECTS = 20    # sections in one message (Slack allows 50 blocks); the rest are on the list
ANTARES_WEB = "https://antares.noirlab.edu/loci"

_lock = threading.Lock()
_thread = None
_measured = {}  # object_id -> (newest alert MJD it was measured at, measure())
status = {"last_check": None, "listed": 0, "fetched": 0, "fast": 0, "posted": {}, "error": None, "capped": False}


def list_name(labeler):
    return f"Fast transients · {labeler}"


# ---------- when ----------

def sun_altitude(when=None, lat=RUBIN_LAT, lon=RUBIN_LON):
    """The Sun's altitude in degrees (low-precision solar position, good to about 0.1 degree, no network needed)."""
    when = when or datetime.now(timezone.utc)
    d = when.timestamp() / 86400 + 2440587.5 - 2451545.0  # days since J2000
    g = math.radians(357.529 + 0.98560028 * d)
    lam = math.radians(280.459 + 0.98564736 * d + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(eps) * math.sin(lam))
    lst = math.radians((280.46061837 + 360.98564736629 * d + lon) % 360)
    ha = lst - ra
    lat = math.radians(lat)
    return math.degrees(math.asin(math.sin(lat) * math.sin(dec) + math.cos(lat) * math.cos(dec) * math.cos(ha)))


def observing(when=None):
    return sun_altitude(when) < SUN_LIMIT_DEG


def _mjd(when):
    return when.timestamp() / 86400 + MJD_UNIX_EPOCH


# ---------- what ----------

def watchers():
    """[(labeler, settings)] with the watch on and a Slack webhook to post to."""
    out = []
    for r in db.query("SELECT labeler FROM daily_settings"):
        cfg = daily.settings(r["labeler"])
        if cfg["fast"] and daily.posts(r["labeler"]):
            out.append((r["labeler"], cfg))
    return out


def measure(lc):
    """What the test reads, from an ANTARES light curve (antares.get_locus)."""
    dets = [p for p in lc["points"] if p["kind"] == "detection" and p.get("mjd") is not None]
    if not dets:
        return None
    _, rate = rejection._rise(dets)
    good = [p for p in dets if p.get("mag") is not None]
    latest = max(good, key=lambda p: p["mjd"]) if good else {}
    lsst = [p for p in dets if p["survey"] == "lsst" and p.get("alert_id")]
    return {
        "locus_id": lc.get("locus_id"),
        "lsst_alert_id": max(lsst, key=lambda p: p["mjd"])["alert_id"] if lsst else None,
        "first_mjd": min(p["mjd"] for p in dets),
        "last_mjd": max(p["mjd"] for p in dets),
        "n_det": len(dets),
        "rise_rate": rate,
        "frac_negative": sum(bool(p.get("is_negative")) for p in dets) / len(dets),
        "sso": any(p.get("ss_object_id") or p.get("ss_name") for p in dets),
        "latest_mag": latest.get("mag"),
        "latest_band": latest.get("band"),
        "latest_survey": latest.get("survey"),
        "latest_mjd": latest.get("mjd"),
    }


def is_fast(m, cfg, now_mjd):
    """Young and rising fast enough by this labeler's settings, and not an asteroid or a mostly negative source."""
    return (m is not None and not m["sso"] and m["frac_negative"] <= 0.5
            and m["first_mjd"] >= now_mjd - cfg["fast_young_days"]
            and m["rise_rate"] is not None and m["rise_rate"] >= cfg["fast_min_rate"])


def _listing_filters(now_mjd, young_days):
    return [{"exists": {"field": "properties.survey.lsst.dia_object_id"}},
            {"range": {"properties.newest_alert_observation_time": {"gte": now_mjd - LOOKBACK_HOURS / 24}}},
            {"range": {"properties.oldest_alert_observation_time": {"gte": now_mjd - young_days}}},
            {"range": {"properties.num_mag_values": {"gte": 2}}},
            {"bool": {"must_not": {"exists": {"field": "properties.survey.lsst.ss_object_id"}}}}]


def _candidates(now_mjd, young_days):
    filters = _listing_filters(now_mjd, young_days)
    loci = nightrun._list(filters, nightrun._slices(filters))
    return [loc for loc in loci if not loc["ss_ids"] and loc["first_mjd"] is not None and loc["last_mjd"] is not None
            and loc["last_mjd"] - loc["first_mjd"] >= MIN_GAP_DAYS]


def _measure_all(loci):
    """{object_id: measure()} for the listed loci, fetching only those with alerts newer than last time."""
    todo = [loc for loc in loci if _measured.get(str(loc["dia_object_id"]), (None,))[0] != loc["last_mjd"]]
    todo.sort(key=lambda loc: -loc["last_mjd"])
    status["capped"] = len(todo) > MAX_FETCH
    todo = todo[:MAX_FETCH]

    def one(loc):
        try:
            return loc, measure(antares.get_locus(loc["locus_id"]))
        except Exception:
            return loc, None  # tried again next check

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for loc, m in pool.map(one, todo):
            if m is not None:
                _measured[str(loc["dia_object_id"])] = (loc["last_mjd"], m)
    status["fetched"] = len(todo)
    return {str(loc["dia_object_id"]): _measured[str(loc["dia_object_id"])][1]
            for loc in loci if str(loc["dia_object_id"]) in _measured}


def _forget_old(now_mjd, young_days):
    for oid in [o for o, (_, m) in _measured.items() if m["first_mjd"] < now_mjd - young_days]:
        del _measured[oid]


# ---------- telling ----------

def _ago(mjd, now_mjd):
    hours = (now_mjd - mjd) * 24
    return f"{hours:.0f} h ago" if hours < 48 else f"{hours / 24:.1f} d ago"


def _stamps(m):
    """ANTARES's cutouts of the latest LSST detection ({science, template, difference}: public PNG URLs), or {}."""
    try:
        return antares.thumbnails(m["lsst_alert_id"]) if m.get("lsst_alert_id") else {}
    except Exception:
        return {}


def _line(oid, m, now_mjd):
    latest = (f"; latest {m['latest_survey'].upper()} {m['latest_band']} = {m['latest_mag']:.1f}, {_ago(m['latest_mjd'], now_mjd)}"
              if m["latest_mag"] is not None else "")
    return (f"*{oid}*: rising {m['rise_rate']:.2f} mag/day, first seen {_ago(m['first_mjd'], now_mjd)}, "
            f"{m['n_det']} detections{latest}")


def _links(oid, m, stamps):
    out = [f"<{daily.LINK_BASE}/vet?object={oid}|vet in DOZYNKI>"]
    if m.get("locus_id"):
        out.append(f"<{ANTARES_WEB}/{m['locus_id']}|ANTARES>")
    out += [f"<{stamps[k]}|{k}>" for k in ("science", "template", "difference") if stamps.get(k)]
    return " · ".join(out)


def _header(labeler, n):
    return (f"DOZYNKI: {n} fast riser{'s' if n != 1 else ''} (young, brightening ≥ "
            f"{daily.settings(labeler)['fast_min_rate']} mag/day)")


def slack_text(labeler, hits, now_mjd, stamps=None):
    """Plain text, for notifications and clients that don't draw blocks."""
    stamps = stamps or {}
    lines = [f"*{_header(labeler, len(hits))}*"]
    lines += [f"• {_line(oid, m, now_mjd)}\n  {_links(oid, m, stamps.get(oid, {}))}" for oid, m in hits]
    lines.append(f"All of them are on the list \"{list_name(labeler)}\" to vet.")
    return "\n".join(lines)


def slack_blocks(labeler, hits, now_mjd, stamps):
    """Block Kit: a section per object, with its latest difference cutout beside it."""
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": _header(labeler, len(hits))[:150]}}]
    for oid, m in hits[:SLACK_MAX_OBJECTS]:
        st = stamps.get(oid, {})
        section = {"type": "section", "text": {"type": "mrkdwn", "text": f"{_line(oid, m, now_mjd)}\n{_links(oid, m, st)}"}}
        if st.get("difference"):
            section["accessory"] = {"type": "image", "image_url": st["difference"], "alt_text": f"{oid} difference cutout"}
        blocks.append(section)
    more = len(hits) - SLACK_MAX_OBJECTS
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                   (f"… and {more} more. " if more > 0 else "") + f"All are on the list \"{list_name(labeler)}\" to vet."}]})
    return blocks


def _already(labeler, object_ids):
    if not object_ids:
        return set()
    marks = ",".join("?" * len(object_ids))
    return {r["object_id"] for r in db.query(f"SELECT object_id FROM fast_alerts WHERE labeler = ? AND object_id IN ({marks})",
                                             (labeler, *object_ids))}


def _tell(labeler, hits, now_mjd):
    """Post the hits to Slack and remember them; returns "sent" or why not."""
    try:
        hits = sorted(hits, key=lambda h: -h[1]["rise_rate"])
        stamps = {oid: _stamps(m) for oid, m in hits[:SLACK_MAX_OBJECTS]}
        slack.post(slack.webhook_for(labeler), slack_text(labeler, hits, now_mjd, stamps),
                   blocks=slack_blocks(labeler, hits, now_mjd, stamps))
    except Exception as e:
        return f"not sent: {daily._why(e)}"  # not recorded, so the next check tries again
    t = db.now()
    for oid, m in hits:
        db.execute("INSERT OR IGNORE INTO fast_alerts (labeler, object_id, rise_rate, first_mjd, sent_at) VALUES (?, ?, ?, ?, ?)",
                   (labeler, oid, m["rise_rate"], m["first_mjd"], t))
    try:
        lists.load(list_name(labeler), "\n".join(oid for oid, _ in hits), owner=labeler,
                   note="Young LSST objects rising fast, posted to Slack by the fast-transient watch (fastwatch.py) "
                        "while Rubin was observing: selected on the light curve, not a random sample")
    except Exception as e:
        print(f"[fastwatch] {labeler}: couldn't add to the list: {type(e).__name__}: {e}")
    return "sent"


def check(now=None, only=None):
    """One check for every watching labeler (or only that one); returns {labeler: [object ids posted]}."""
    now = now or datetime.now(timezone.utc)
    now_mjd = _mjd(now)
    who = [(lab, cfg) for lab, cfg in watchers() if only is None or lab == only]
    if not who:
        return {}
    young = max(cfg["fast_young_days"] for _, cfg in who)
    with _lock:
        loci = _candidates(now_mjd, young)
        measured = _measure_all(loci)
        _forget_old(now_mjd, young)
    fast_any = set()
    posted = {}
    for labeler, cfg in who:
        hits = [(oid, m) for oid, m in measured.items() if is_fast(m, cfg, now_mjd)]
        fast_any |= {oid for oid, _ in hits}
        done = _already(labeler, [oid for oid, _ in hits])
        hits = [(oid, m) for oid, m in hits if oid not in done]
        if hits:
            result = _tell(labeler, hits, now_mjd)
            posted[labeler] = [oid for oid, _ in hits] if result == "sent" else []
            if result != "sent":
                print(f"[fastwatch] {labeler}: {result}")
    status.update(last_check=db.now(), listed=len(loci), fast=len(fast_any), posted={k: len(v) for k, v in posted.items()},
                  error=None)
    return posted


def _loop():
    last = 0.0
    while True:
        if time.monotonic() - last >= EVERY and observing():
            last = time.monotonic()
            try:
                check()
            except Exception as e:  # a broker down, say: the next check tries again
                status["error"] = daily._why(e)
                print(f"[fastwatch] check failed: {status['error']}")
        time.sleep(60)


def start():
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_loop, daemon=True)
        _thread.start()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run one fast-transient check now and post what's new to Slack.")
    parser.add_argument("--labeler", default=LABELER)
    args = parser.parse_args(argv)
    if not daily.settings(args.labeler)["fast"]:
        print(f"The fast-transient watch is off for {args.labeler}: turn it on on the Jobs page.")
        return
    posted = check(only=args.labeler)
    print(f"{status['listed']} young LSST objects alerted in the last {LOOKBACK_HOURS:g} h; {status['fetched']} fetched, "
          f"{status['fast']} fast; posted {len(posted.get(args.labeler, []))} new."
          + (f" (only the newest {MAX_FETCH} fetched)" if status["capped"] else ""))
    print(f"Sun at Cerro Pachón: {sun_altitude():.1f}°, {'observing' if observing() else 'daytime: the server checks only below ' + str(SUN_LIMIT_DEG) + '°'}")


if __name__ == "__main__":
    main()
