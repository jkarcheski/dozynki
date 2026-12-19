"""Independent crossmatching, so labels don't inherit a broker's host association.

All catalogs are queried in parallel; any that fail or time out are reported
in `errors` rather than blocking the page.
"""

import io
import math
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

import numpy as np
import pandas as pd
import requests
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time

from . import db
from .config import DATALAB_ANON_TOKEN, DATALAB_QUERY, HTTP_TIMEOUT, XMATCH_RADIUS_ARCSEC

QUERY_TIMEOUT = 45
DOWN_SECONDS = 300  # after a catalog times out, skip it for this long instead of waiting out every query
RUBIN_OBS_CODE = "X05"
# catalogs whose server is checked with a quick connect before the query, so a host that is down costs
# PROBE_TIMEOUT instead of QUERY_TIMEOUT (and SIMBAD's client, which retries, much more)
HOSTS = {"gaia": "vizier.cds.unistra.fr", "ps1": "vizier.cds.unistra.fr", "milliquas": "vizier.cds.unistra.fr",
         "simbad": "simbad.cds.unistra.fr", "ned": "ned.ipac.caltech.edu", "first": "ssp.imcce.fr", "last": "ssp.imcce.fr"}
PROBE_TIMEOUT = 5


def _clean(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return None
    if isinstance(v, np.generic):
        v = v.item()
        return None if isinstance(v, float) and not math.isfinite(v) else v
    if np.ma.is_masked(v):
        return None
    return v


def _records(df):
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict("records")]


def _sep_and_offset(ra0, dec0, ra, dec):
    """Separation (arcsec) and east/north offsets of (ra, dec) relative to (ra0, dec0)."""
    d_east = (ra - ra0) * math.cos(math.radians(dec0)) * 3600
    d_north = (dec - dec0) * 3600
    return math.hypot(d_east, d_north), d_east, d_north


def _with_offsets(rows, ra0, dec0, ra_key, dec_key):
    for r in rows:
        if r.get(ra_key) is None:
            continue
        r["sep"], r["d_east"], r["d_north"] = _sep_and_offset(ra0, dec0, r[ra_key], r[dec_key])
    return sorted([r for r in rows if "sep" in r], key=lambda r: r["sep"])


def legacy_survey(ra, dec, radius):
    sql = (
        "SELECT t.ls_id, t.ra, t.dec, t.type, t.mag_g, t.mag_r, t.mag_z, t.shape_r, t.shape_e1, t.shape_e2, "
        "p.z_phot_median, p.z_phot_l68, p.z_phot_u68, p.z_spec "
        "FROM ls_dr10.tractor AS t LEFT JOIN ls_dr10.photo_z AS p ON t.ls_id = p.ls_id "
        f"WHERE q3c_radial_query(t.ra, t.dec, {ra}, {dec}, {radius}/3600.)"
    )
    r = requests.get(
        DATALAB_QUERY,
        params={"sql": sql, "ofmt": "csv", "async": "false"},
        headers={"X-DL-AuthToken": DATALAB_ANON_TOKEN},
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    rows = _with_offsets(_records(df), ra, dec, "ra", "dec")
    for row in rows:
        row["z_spec"] = row["z_spec"] if row.get("z_spec") is not None and row["z_spec"] > -1 else None
        row.update(_ellipse(row))
        if row.get("type") != "PSF" and row.get("dlr"):
            row["d_dlr"] = row["sep"] / row["dlr"]
    return rows


def _ellipse(row):
    """Tractor shape -> semi-axes and PA, plus the directional light radius toward the transient.

    DLR follows Gupta et al. (2016): the galaxy's elliptical radius along the
    direction to the transient. Tractor e1/e2 -> PA convention is approximate
    here, so treat d_dlr as a ranking aid, not a precise measurement.
    """
    r_e = row.get("shape_r") or 0
    if r_e <= 0:
        return {"a": None, "b": None, "pa_deg": None, "dlr": None}
    e1, e2 = row.get("shape_e1") or 0, row.get("shape_e2") or 0
    e = min(math.hypot(e1, e2), 0.99)
    ab = (1 - e) / (1 + e)
    theta = 0.5 * math.atan2(e2, e1)  # PA, east of north
    a, b = r_e, r_e * ab
    # direction from galaxy to transient, measured east of north
    psi = math.atan2(-row["d_east"], -row["d_north"])
    dphi = psi - theta
    dlr = a * b / math.hypot(a * math.sin(dphi), b * math.cos(dphi))
    return {"a": a, "b": b, "pa_deg": math.degrees(theta), "dlr": dlr}


VIZIER_CATALOGS = {
    "gaia": ("I/355/gaiadr3", ["Source", "RA_ICRS", "DE_ICRS", "Gmag", "BP-RP", "Plx", "e_Plx", "pmRA", "e_pmRA", "pmDE", "e_pmDE", "RUWE"]),
    "ps1": ("II/349/ps1", ["objID", "RAJ2000", "DEJ2000", "gmag", "rmag", "imag", "zmag"]),
    "milliquas": ("VII/294", ["Name", "RAJ2000", "DEJ2000", "Type", "z", "Qpct"]),
}


def vizier(key, ra, dec, radius):
    from astroquery.vizier import Vizier

    catalog, cols = VIZIER_CATALOGS[key]
    v = Vizier(columns=cols, row_limit=200, timeout=QUERY_TIMEOUT)
    res = v.query_region(SkyCoord(ra, dec, unit="deg"), radius=radius * u.arcsec, catalog=catalog)
    if not res:
        return []
    df = res[0].to_pandas()
    ra_key, dec_key = cols[1], cols[2]
    rows = _with_offsets(_records(df), ra, dec, ra_key, dec_key)
    if key == "gaia":
        for r in rows:
            plx_snr = (r["Plx"] / r["e_Plx"]) if r.get("Plx") is not None and r.get("e_Plx") else None
            pm_snr = None
            if r.get("pmRA") is not None and r.get("e_pmRA") and r.get("pmDE") is not None and r.get("e_pmDE"):
                pm_snr = math.hypot(r["pmRA"] / r["e_pmRA"], r["pmDE"] / r["e_pmDE"])
            r["plx_snr"], r["pm_snr"] = plx_snr, pm_snr
            r["likely_star"] = bool((plx_snr or 0) > 5 or (pm_snr or 0) > 5)
    return rows


def simbad(ra, dec, radius):
    from astroquery.simbad import Simbad

    s = Simbad()
    s.TIMEOUT = QUERY_TIMEOUT
    s.add_votable_fields("otype", "rvz_redshift")
    t = s.query_region(SkyCoord(ra, dec, unit="deg"), radius=radius * u.arcsec)
    if t is None or len(t) == 0:
        return []
    df = t.to_pandas()[["main_id", "ra", "dec", "otype", "rvz_redshift"]]
    return _with_offsets(_records(df), ra, dec, "ra", "dec")


def ned(ra, dec, radius):
    from astroquery.ipac.ned import Ned

    t = Ned.query_region(SkyCoord(ra, dec, unit="deg"), radius=radius * u.arcsec)
    if t is None or len(t) == 0:
        return []
    # Redshift Flag: NED adds PHOT or EST to a non-spectroscopic redshift (the vetter's host redshifts read it)
    df = t.to_pandas()
    flag = df["Redshift Flag"] if "Redshift Flag" in df else pd.Series("", index=df.index)
    df["Redshift Flag"] = flag.fillna("").astype(str).str.strip()
    df = df[["Object Name", "RA", "DEC", "Type", "Redshift", "Redshift Flag"]]
    df.columns = ["name", "ra", "dec", "type", "z", "z_flag"]
    return _with_offsets(_records(df), ra, dec, "ra", "dec")


def skybot(ra, dec, mjd, radius):
    """Known solar-system objects near the position at the epoch of a detection."""
    from astroquery.imcce import Skybot

    try:
        t = Skybot.cone_search(
            SkyCoord(ra, dec, unit="deg"), radius * u.arcsec, Time(mjd, format="mjd"), location=RUBIN_OBS_CODE
        )
    except RuntimeError as e:  # raised when nothing is found
        if "No solar system object" in str(e):
            return []
        raise
    df = t.to_pandas()
    keep = [c for c in ["Number", "Name", "RA", "DEC", "V", "centerdist", "RA_rate", "DEC_rate"] if c in df]
    rows = _records(df[keep])
    for r in rows:
        r["sep"] = float(r.pop("centerdist", None) or 0)
    return sorted(rows, key=lambda r: r["sep"])


def ztf_objects(ra, dec, radius):
    """ZTF objects by position (ALeRCE cone search), independent of ANTARES's association.

    ALeRCE's class/probability columns are dropped so nothing here is a classifier opinion.
    """
    from alerce.core import Alerce

    res = Alerce().query_objects(survey="ztf", ra=ra, dec=dec, radius=radius, page_size=50, format="json")
    keep = ["oid", "meanra", "meandec", "ndet", "ndethist", "firstmjd", "lastmjd"]
    rows = [{k: _clean(r.get(k)) for k in keep} for r in res.get("items", [])]
    return _with_offsets(rows, ra, dec, "meanra", "meandec")


def context(ra, dec):
    c = SkyCoord(ra, dec, unit="deg")
    return {
        "gal_l": float(c.galactic.l.deg),
        "gal_b": float(c.galactic.b.deg),
        "ecl_lat": float(c.barycentrictrueecliptic.lat.deg),
    }


_down = {}  # catalog name -> time.time() until which it is skipped
_down_lock = threading.Lock()


def _probed(name, fn, args):
    """fn(*args), once name's server (if it has one in HOSTS) answers a connect; a Timeout if it doesn't,
    so _run_jobs skips it for DOWN_SECONDS like any other timeout."""
    if name in HOSTS:
        try:
            socket.create_connection((HOSTS[name], 443), PROBE_TIMEOUT).close()
        except OSError as e:
            raise requests.ConnectTimeout(f"{HOSTS[name]} unreachable ({type(e).__name__})") from None
    return fn(*args)


def _server_down(e):
    """Whether e says the catalog's server is down or its service missing (a timeout, a dropped connection, a 404
    or 5xx, SIMBAD's TAP service not found), not that this one query failed: such a catalog is skipped for
    DOWN_SECONDS. CDS answered every query with a 404 for days, and each object still waited for the answer."""
    if "Timeout" in type(e).__name__ or isinstance(e, requests.ConnectionError):
        return True
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return e.response.status_code == 404 or e.response.status_code >= 500
    return type(e).__name__ == "DALServiceError"  # pyvo; not its subclass DALQueryError, a bad query


def _run_jobs(jobs, out):
    with _down_lock:
        down = {name: until for name, until in _down.items() if until > time.time() and name in jobs}
    for name, until in down.items():
        out["errors"][name] = f"skipped: failed recently (retrying after {time.strftime('%H:%M', time.localtime(until))})"
        out[name] = None
    jobs = {name: job for name, job in jobs.items() if name not in down}
    if not jobs:
        return out
    pool = ThreadPoolExecutor(max_workers=len(jobs))
    futures = {name: pool.submit(_probed, name, fn, args) for name, (fn, args) in jobs.items()}
    wait(futures.values(), timeout=QUERY_TIMEOUT)
    for name, f in futures.items():
        if not f.done():
            out["errors"][name] = "timed out"
            out[name] = None
            with _down_lock:
                _down[name] = time.time() + DOWN_SECONDS
        elif f.exception():
            out["errors"][name] = f"{type(f.exception()).__name__}: {f.exception()}"
            out[name] = None
            if _server_down(f.exception()):
                with _down_lock:
                    _down[name] = time.time() + DOWN_SECONDS
        else:
            out[name] = f.result()
    pool.shutdown(wait=False, cancel_futures=True)
    return out


def _jobs(ra, dec, radius):
    return {
        "legacy_survey": (legacy_survey, (ra, dec, radius)),
        "gaia": (vizier, ("gaia", ra, dec, radius)),
        "ps1": (vizier, ("ps1", ra, dec, radius)),
        "milliquas": (vizier, ("milliquas", ra, dec, radius)),
        "simbad": (simbad, (ra, dec, radius)),
        "ned": (ned, (ra, dec, radius)),
        "ztf": (ztf_objects, (ra, dec, min(radius, 30))),
    }


MAX_HOSTS = 5
# What a trimmed crossmatch keeps of its best host, for the rules (rejection.features), the similar page and
# the export: position, offset, DLR, type, r magnitude, size and photo-z.
TOP_HOST_FIELDS = ("ls_id", "ra", "dec", "sep", "d_dlr", "type", "mag_r", "shape_r",
                   "z_phot_median", "z_phot_l68", "z_phot_u68", "z_spec")


def _with_hosts(out):
    """Rank the Legacy Survey galaxies by DLR, stored as their ls_ids (host_ids) so each is kept once, in
    legacy_survey; expand() turns them back into host_candidates when the crossmatch is read."""
    out = {k: v for k, v in out.items() if k != "host_candidates"}
    galaxies = [g for g in out.get("legacy_survey") or [] if g.get("d_dlr") is not None]
    out["host_ids"] = [g["ls_id"] for g in sorted(galaxies, key=lambda g: g["d_dlr"])[:MAX_HOSTS]]
    return out


def expand(xm):
    """A cached crossmatch as everything reads it: host_candidates as full Legacy Survey rows, best first.
    Crossmatches cached before host_ids keep the host_candidates they were stored with, as do trimmed ones."""
    if not isinstance(xm, dict) or "host_ids" not in xm:
        return xm
    by_id = {g["ls_id"]: g for g in xm.get("legacy_survey") or []}
    out = {k: v for k, v in xm.items() if k != "host_ids"}
    out["host_candidates"] = [by_id[i] for i in xm["host_ids"] if i in by_id]
    return out


def compact(xm):
    """A crossmatch as it is stored: host candidates as host_ids where its Legacy Survey list has them."""
    if not isinstance(xm, dict) or xm.get("ls_trimmed") or xm.get("legacy_survey") is None or "host_candidates" not in xm:
        return xm
    ids = {g["ls_id"] for g in xm["legacy_survey"]}
    if not all(h.get("ls_id") in ids for h in xm["host_candidates"]):
        return xm
    out = {k: v for k, v in xm.items() if k != "host_candidates"}
    out["host_ids"] = [h["ls_id"] for h in xm["host_candidates"]]
    return out


def trim(xm):
    """A labeled object's crossmatch without its Legacy Survey list, which can be looked up again (fill_trimmed):
    only the best host's TOP_HOST_FIELDS are kept, for the rules. The host the labeler chose is in the label."""
    xm = expand(xm)
    if not isinstance(xm, dict) or xm.get("ls_trimmed") or xm.get("legacy_survey") is None:
        return xm
    top = (xm.get("host_candidates") or [])[:1]
    out = {k: v for k, v in xm.items() if k not in ("legacy_survey", "host_candidates", "host_ids")}
    return out | {"legacy_survey": None, "ls_trimmed": True,
                  "host_candidates": [{k: h.get(k) for k in TOP_HOST_FIELDS} for h in top]}


def fill_trimmed(xm):
    """A trimmed crossmatch with its Legacy Survey list looked up again (for the vetter); unchanged if that fails."""
    if not xm.get("ls_trimmed"):
        return xm
    try:
        rows = legacy_survey(xm["ra"], xm["dec"], xm["radius_arcsec"])
    except Exception:
        return xm
    out = {k: v for k, v in xm.items() if k not in ("ls_trimmed", "host_candidates")}
    return _with_hosts(out | {"legacy_survey": rows})


OFF = "switched off"  # a catalog's error when the labeler who loaded the object had it off (switches.py)


def run(ra, dec, radius=XMATCH_RADIUS_ARCSEC, skip=frozenset()):
    """Every catalog except those in skip, which are recorded with the error OFF for a later load to fill in."""
    out = {"ra": ra, "dec": dec, "radius_arcsec": radius, "context": context(ra, dec), "errors": {}}
    jobs = _jobs(ra, dec, radius)
    for name in skip & jobs.keys():
        out[name], out["errors"][name] = None, OFF
    _run_jobs({name: job for name, job in jobs.items() if name not in skip}, out)
    return _with_hosts(out)


def switched_off(out):
    """The catalogs a crossmatch skipped because they were switched off."""
    return {name for name, e in (out.get("errors") or {}).items() if e == OFF}


def fill_missing(out, names=None):
    """Re-query only the catalogs that failed in a crossmatch (or just names among them), keeping the rest."""
    jobs = {name: job for name, job in _jobs(out["ra"], out["dec"], out["radius_arcsec"]).items()
            if name in out["errors"] and (names is None or name in names)}
    retry = {"errors": {}}
    _run_jobs(jobs, retry)
    errors = {name: e for name, e in out["errors"].items() if name not in jobs} | retry.pop("errors")
    return _with_hosts({**out, **retry, "errors": errors})


def run_skybot(ra, dec, detection_mjds):
    """SkyBoT at the first and latest detections: a mover shows up at one, rarely both.

    Kept separate from run() because the IMCCE service can be very slow.
    """
    jobs = {}
    for label, mjd in {"first": min(detection_mjds, default=None), "last": max(detection_mjds, default=None)}.items():
        if mjd is not None:
            jobs[label] = (skybot, (ra, dec, mjd, 60))
    out = {"epochs": {"first": min(detection_mjds, default=None), "last": max(detection_mjds, default=None)}, "errors": {}}
    return _run_jobs(jobs, out) if jobs else out


db.READERS["xmatch"] = expand  # every cache read of a crossmatch gets its host_candidates back
