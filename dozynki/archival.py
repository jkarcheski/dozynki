"""Archival light curves at the object's position, for events that never reached TNS (or YSE PZ).

Two position searches, neither needing a login:
  - ZTF from IRSA's light-curve service (data releases, 2018 on): PSF magnitudes measured on the science
    images, not difference images, so a transient on a galaxy shows as a brightening of the galaxy's light.
  - Pan-STARRS1 DR2 single-epoch detections from MAST (2009-2014): catalog detections on single exposures,
    so mostly bright or long-lived activity.
Both are total brightness, so the vetter draws them in the sci mag view only. Detections only: neither
service gives upper limits.

The search runs only when someone asks: the vetter's "Load archival" button, a filter with an archival rule
(screen.py), or a new label (assemble.slim), which keeps only summarize()'s per-band numbers, all the rules
need. The points are kept while nobody has labeled the object, so the vetter can draw them.

A failed survey is reported in `errors` and retried once the failure is older than DOWN_SECONDS. The two surveys are searched at the same time, and after any failure a survey
is skipped for DOWN_SECONDS, so an outage doesn't stall every object.
"""

import io
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

RADIUS_ARCSEC = 1.5
TIMEOUT = 30
DOWN_SECONDS = 300
IRSA_ZTF = "https://irsa.ipac.caltech.edu/cgi-bin/ZTF/nph_light_curves"
MAST_PS1 = "https://catalogs.mast.stsci.edu/api/v0.1/panstarrs/dr2/detection.csv"
PS1_BANDS = {1: "g", 2: "r", 3: "i", 4: "z", 5: "y"}
PS1_MIN_QF = 0.9  # psfQfPerfect: fraction of the PSF on unmasked pixels

_down = {}  # survey -> time.time() until which it is skipped
_down_lock = threading.Lock()


def _point(survey, mjd, band, mag, mag_err):
    return {"survey": survey, "mjd": float(mjd), "band": band, "mag": float(mag),
            "mag_err": float(mag_err) if mag_err is not None and math.isfinite(mag_err) else None}


def _csv(r):
    """A CSV response as a DataFrame; MAST answers "nothing here" with an empty body, not just a header."""
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text)) if r.text.strip() else pd.DataFrame()


def ztf(ra, dec):
    """ZTF data-release detections with clean flags (catflags 0)."""
    pos = f"CIRCLE {ra} {dec} {RADIUS_ARCSEC / 3600}"
    df = _csv(requests.get(IRSA_ZTF, params={"POS": pos, "FORMAT": "csv"}, timeout=TIMEOUT))
    if df.empty:
        return []
    df = df[(df["catflags"] == 0) & df["mag"].notna()]
    return [_point("ztf_dr", m.mjd, m.filtercode[-1:], m.mag, m.magerr) for m in df.itertuples()]


def ps1(ra, dec):
    """Pan-STARRS1 DR2 single-epoch PSF detections, mostly unmasked (PS1_MIN_QF)."""
    params = {"ra": ra, "dec": dec, "radius": RADIUS_ARCSEC / 3600, "pagesize": 5000,
              "columns": "[obsTime,filterID,psfFlux,psfFluxErr,psfQfPerfect]"}
    df = _csv(requests.get(MAST_PS1, params=params, timeout=TIMEOUT))
    if df.empty:
        return []
    df = df[(df["psfFlux"] > 0) & (df["psfQfPerfect"] >= PS1_MIN_QF)]
    mag = -2.5 * (df["psfFlux"] / 3631).apply(math.log10)  # psfFlux is in Jy
    err = 1.0857 * df["psfFluxErr"] / df["psfFlux"]
    return [_point("ps1", t, PS1_BANDS.get(f, "?"), m, e) for t, f, m, e in zip(df["obsTime"], df["filterID"], mag, err)]


SURVEYS = {"ztf_dr": ztf, "ps1": ps1}


def _fetch(name, ra, dec):
    """One survey's points; any failure skips it for DOWN_SECONDS (IRSA reports its own outages as 400s)."""
    try:
        return SURVEYS[name](ra, dec), None
    except Exception as e:
        with _down_lock:
            _down[name] = time.time() + DOWN_SECONDS
        return [], f"{type(e).__name__}: {e}"


def run(ra, dec):
    """Both surveys at once, so the search takes as long as the slower one."""
    out = {"points": [], "errors": {}}
    with _down_lock:
        names = [name for name in SURVEYS if _down.get(name, 0) <= time.time()]
    for name in SURVEYS.keys() - names:
        out["errors"][name] = "skipped: it failed a moment ago"
    with ThreadPoolExecutor(max_workers=len(SURVEYS)) as pool:
        for name, (points, error) in zip(names, pool.map(lambda name: _fetch(name, ra, dec), names)):
            out["points"] += points
            if error:
                out["errors"][name] = error
    return out


def _median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def summarize(data):
    """An archival search as numbers per survey and band, without the points: n, median and mean magnitude,
    scatter (1.4826 x the median absolute deviation), median error and the first and last MJD. Already
    summarized searches come back as they are."""
    if data is None or "summary" in data:
        return data
    by = {}
    for p in data.get("points") or []:
        by.setdefault(p["survey"], {}).setdefault(p["band"], []).append(p)
    summary = {}
    for survey, bands in by.items():
        for band, pts in bands.items():
            mags = [p["mag"] for p in pts]
            med = _median(mags)
            summary.setdefault(survey, {})[band] = {
                "n": len(pts), "median": med, "mean": sum(mags) / len(mags),
                "scatter": 1.4826 * _median(abs(m - med) for m in mags),
                "median_err": _median(p.get("mag_err") for p in pts),
                "mjd": [min(p["mjd"] for p in pts), max(p["mjd"] for p in pts)],
            }
    return {"summary": summary, "errors": data.get("errors") or {}}
