"""Euclid DR1 at the object's position, from ESA's Euclid Science Archive (eas.esac.esa.int), no login needed,
plus the Euclid DR1 strong-lens list as Lasair publishes it.

Euclid sends no alerts: its data come in releases (Q1, DR1, ...), deep stacks that mostly saw each field once, so
this is host and environment context, not a light curve. The lookup is cheap first and only then thorough:
  1. coverage: is the position on a DR1 VIS mosaic? (one ~1 s query; most of the sky isn't, and then that's all)
  2. if it is, the sources within RADIUS_ARCSEC from the wide and deep MER catalogs (one cone each), then their
     photo-z, star/galaxy/QSO class, NISP spectroscopic redshift and whether a NISP spectrum exists, looked up
     by object_id (one query per table, all at once: ESA's service times out on the same thing as one join).
The spectrum itself (spectrum()) and a VIS image (cutout_png()) are fetched only when the vetter asks.

NISP's red grism covers 1.2-1.9 um, so its redshifts rest mostly on H-alpha at 0.9 < z < 1.8: a nearby bright
galaxy's spe_z is often a wrong line identification. The vetter shows spe_z beside photo-z for that reason.

The strong lenses (lenses()) are Lasair's public watchlist of the Euclid DR1 lens catalog (ECLIPSE, 15k systems),
downloaded once into DATA_DIR and refreshed weekly; each lens carries its own match radius. Lasair matches the
same list against every LSST alert, so this only adds it for objects Lasair didn't flag (ZTF, older objects).
"""

import io
import math
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

from .config import DATA_DIR

TAP = "https://eas.esac.esa.int/tap-server/tap/sync"
DATA = "https://eas.esac.esa.int/sas-dd/data"
CUTOUT = "https://eas.esac.esa.int/sas-cutout/cutout"
RELEASE = "dr1"
RADIUS_ARCSEC = 5.0
MAX_SOURCES = 10
SAME_SOURCE_ARCSEC = 0.5  # a source in two of the catalogs (deep and wide stacks of one field) is shown once
TIMEOUT = 60
DOWN_SECONDS = 300  # after a failure, don't ask ESA again for this long
# the DR1 tables for each catalog, deepest first: (MER catalog, photo-z, class, spectroscopic z, spectrum files)
SURVEYS = {
    "deep": ("mer_catalogue_deep_survey", "phz_photo_z_deep_survey", "phz_classification_deep_survey",
             "spectro_z_spe_galaxy_candidates_deep", "spectra_source_deep"),
    "deep_mode": ("mer_catalogue_deep_mode", "phz_photo_z_deep_mode", "phz_classification_deep_mode",
                  "spectro_z_spe_galaxy_candidates_deep", "spectra_source_deep"),
    "wide": ("mer_catalogue_wide_survey", "phz_photo_z_wide", "phz_classification_wide",
             "spectro_z_spe_galaxy_candidates_wide_survey", "spectra_source_wide"),
    # wide-mode tiles; deep_mode above is the auxiliary fields (COSMOS and the like). MER and photo-z have their
    # own tables per mode, the spectra are shared
    "wide_mode": ("mer_catalogue_wide_mode", "phz_photo_z_wide", "phz_classification_wide",
                  "spectro_z_spe_galaxy_candidates_wide", "spectra_source_wide"),
}
PHZ_CLASS = {1: "star", 2: "galaxy", 4: "QSO"}  # phz_classification bits; others are mixes or undecided
LENSES_URL = "https://lasair.lsst.ac.uk/watchlists/1192/cat/"
LENSES_PAGE = "https://lasair.lsst.ac.uk/watchlists/1192/"
LENSES_FILE = DATA_DIR / "euclid_dr1_lenses.csv"
LENSES_MAX_AGE = 7 * 86400

_down_until = 0.0
_lenses = None  # (loaded_at, DataFrame)
_lens_lock = threading.Lock()


def _tap(adql):
    r = requests.post(TAP, data={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}, timeout=TIMEOUT)
    r.raise_for_status()
    if r.text.lstrip().startswith("<"):  # ESA reports query errors and timeouts as a VOTable, sometimes with 200
        raise RuntimeError(r.text.split("QUERY_STATUS")[-1][:300].strip(' ">\n'))
    return pd.read_csv(io.StringIO(r.text), dtype={"object_id": "int64", "source_id": "int64"})


def _num(v, digits=None):
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or pd.isna(v):
        return None
    v = float(v)
    return round(v, digits) if digits is not None else v


def _mag(flux_ujy):
    """AB magnitude of a MER flux (microjansky)."""
    f = _num(flux_ujy)
    return round(23.9 - 2.5 * math.log10(f), 3) if f and f > 0 else None


def coverage(ra, dec):
    """The DR1 VIS mosaics the position falls on: [{tile, file_path}] (file_path is what cutout_png needs)."""
    df = _tap(f"SELECT tile_index, file_path, file_name FROM {RELEASE}.mosaic_product "
              f"WHERE filter_name = 'VIS' AND 1 = CONTAINS(POINT('ICRS', {ra:.7f}, {dec:.7f}), fov)")
    tiles = {}  # a tile has a mosaic per processing (DATA_RELEASE, DATA_RELEASE_DEEP, ...): one is enough for a cutout
    for r in df.itertuples():
        tiles.setdefault(int(r.tile_index), f"{r.file_path}/{r.file_name}")
    return [{"tile": t, "file_path": f} for t, f in tiles.items()]


def _cone(survey, ra, dec):
    mer = SURVEYS[survey][0]
    r = RADIUS_ARCSEC / 3600
    return _tap(f"SELECT object_id, right_ascension, declination, flux_detection_total, flux_vis_psf, flux_h_templfit, "
                f"point_like_prob, spurious_flag, det_quality_flag, semimajor_axis FROM {RELEASE}.{mer} "
                f"WHERE 1 = CONTAINS(POINT('ICRS', right_ascension, declination), CIRCLE('ICRS', {ra:.7f}, {dec:.7f}, {r:.7f}))")


def _details(survey, ids):
    """photo-z, class, spectroscopic z (best solution) and spectrum file per object_id, each table at once."""
    _, phz, cls, spe, files = SURVEYS[survey]
    idl = ", ".join(str(i) for i in ids)
    queries = {
        "phz": f"SELECT object_id, phz_median, phz_70_int FROM {RELEASE}.{phz} WHERE object_id IN ({idl})",
        "cls": f"SELECT object_id, phz_classification FROM {RELEASE}.{cls} WHERE object_id IN ({idl})",
        "spe": f"SELECT object_id, spe_z, spe_z_err, spe_z_prob FROM {RELEASE}.{spe} WHERE spe_rank = 0 AND object_id IN ({idl})",
        "spec": f"SELECT source_id AS object_id, file_name FROM {RELEASE}.{files} WHERE source_id IN ({idl})",
    }
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        out = dict(zip(queries, pool.map(_tap, queries.values())))
    return {k: {int(r["object_id"]): r for r in df.to_dict("records")} for k, df in out.items()}


def _interval(s):
    """phz_70_int, stored as the text "(lo, hi)"."""
    try:
        lo, hi = (float(x) for x in str(s).strip("()[] ").split(","))
        return [round(lo, 3), round(hi, 3)]
    except ValueError:
        return None


def _sources(survey, ra, dec):
    cone = _cone(survey, ra, dec)
    if cone.empty:
        return []
    cosd = math.cos(math.radians(dec))
    cone["d_east"] = (cone["right_ascension"] - ra) * cosd * 3600
    cone["d_north"] = (cone["declination"] - dec) * 3600
    cone["sep"] = np.hypot(cone["d_east"], cone["d_north"])
    cone = cone[cone["spurious_flag"].fillna(0) == 0].sort_values("sep").head(MAX_SOURCES)
    if cone.empty:
        return []
    d = _details(survey, cone["object_id"].tolist())
    out = []
    for r in cone.to_dict("records"):
        oid = int(r["object_id"])
        phz, cls, spe = d["phz"].get(oid, {}), d["cls"].get(oid, {}), d["spe"].get(oid, {})
        c = cls.get("phz_classification")
        out.append({
            "survey": survey, "object_id": str(oid),  # a string: JavaScript can't hold 19-digit integers
            "ra": r["right_ascension"], "dec": r["declination"],
            "sep": round(r["sep"], 2), "d_east": round(r["d_east"], 2), "d_north": round(r["d_north"], 2),
            "mag_vis": _mag(r["flux_detection_total"]), "mag_vis_psf": _mag(r["flux_vis_psf"]),
            "mag_h": _mag(r["flux_h_templfit"]), "point_like_prob": _num(r["point_like_prob"], 3),
            "semimajor_arcsec": _num(r["semimajor_axis"] * 0.1 if _num(r["semimajor_axis"]) else None, 2),  # MER pixels: 0.1"
            "det_quality_flag": int(r["det_quality_flag"]) if _num(r["det_quality_flag"]) is not None else None,
            "phz_class": PHZ_CLASS.get(int(c)) if _num(c) is not None else None,
            "z_phot": _num(phz.get("phz_median"), 3), "z_phot_70": _interval(phz.get("phz_70_int")),
            "z_spec": _num(spe.get("spe_z"), 4), "z_spec_err": _num(spe.get("spe_z_err"), 4),
            "z_spec_prob": _num(spe.get("spe_z_prob"), 3),
            "has_spectrum": oid in d["spec"],
        })
    return out


def _merge(found):
    """The sources of every catalog nearest first, each sky source once: from the first catalog in SURVEYS order
    that has it (the deep stack before the wide one), the others it is also in listed in "also_in", and what only
    they have filled in from them. spectrum_id is the catalog entry whose NISP spectrum ESA holds, if any."""
    kept = []
    for s in sorted((s for f in found for s in f), key=lambda s: list(SURVEYS).index(s["survey"])):
        s = dict(s, spectrum_id=s["object_id"] if s["has_spectrum"] else None)
        twin = next((k for k in kept if math.hypot(k["d_east"] - s["d_east"], k["d_north"] - s["d_north"]) < SAME_SOURCE_ARCSEC), None)
        if not twin:
            kept.append(s)
            continue
        twin.setdefault("also_in", []).append(s["survey"])
        for key in ("z_spec", "z_spec_err", "z_spec_prob", "z_phot", "z_phot_70", "phz_class", "spectrum_id"):
            if twin.get(key) is None and s.get(key) is not None:
                twin[key] = s[key]
        twin["has_spectrum"] = twin["spectrum_id"] is not None
    return sorted(kept, key=lambda s: s["sep"])


def lookup(ra, dec):
    """Coverage first; sources only where DR1 has imaging. Never raises: a failure is reported in "error" (and ESA
    is left alone for DOWN_SECONDS), the strong-lens matches come from the local list either way."""
    global _down_until
    out = {"release": RELEASE.upper(), "radius_arcsec": RADIUS_ARCSEC, "covered": None, "tiles": [], "sources": [],
           "lenses": [], "error": None}
    try:
        out["lenses"] = lenses(ra, dec)
    except Exception as e:
        out["lenses_error"] = f"{type(e).__name__}: {e}"
    if _down_until > time.time():
        out["error"] = "skipped: the Euclid archive failed a moment ago"
        return out
    try:
        out["tiles"] = coverage(ra, dec)
        out["covered"] = bool(out["tiles"])
        if out["covered"]:
            with ThreadPoolExecutor(max_workers=len(SURVEYS)) as pool:
                found = list(pool.map(lambda s: _sources(s, ra, dec), SURVEYS))
            out["sources"] = _merge(found)
    except Exception as e:
        _down_until = time.time() + DOWN_SECONDS
        out["error"] = f"{type(e).__name__}: {e}"[:400]
    return out


def spectrum(object_id):
    """One source's NISP red-grism spectrum (SIR combined, 1.2-1.9 um) from ESA: wavelength (Angstrom), flux and
    its 1-sigma error (1e-16 erg/s/cm2/A), with masked or zero-variance pixels left out."""
    from astropy.io import fits

    r = requests.get(DATA, params={"ID": str(int(object_id)), "RELEASE": RELEASE, "RETRIEVAL_TYPE": "SPECTRA_RGS",
                                   "USE_ZIP_ALWAYS": "true"}, timeout=TIMEOUT)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = [n for n in z.namelist() if n.endswith(".fits")]
        if not names:
            return None
        with fits.open(io.BytesIO(z.read(names[0]))) as hdul:
            d = hdul[1].data
            wl, flux, var, mask = (np.asarray(d[c], dtype=float) for c in ("WAVELENGTH", "SIGNAL", "VAR", "MASK"))
    good = (var > 0) & np.isfinite(flux) & ((mask.astype(int) & 1) == 0)
    return {"object_id": str(object_id), "unit": "1e-16 erg/s/cm2/A",
            "wavelength": np.round(wl[good], 1).tolist(), "flux": np.round(flux[good], 5).tolist(),
            "err": np.round(np.sqrt(var[good]), 5).tolist()}


def cutout_png(file_path, ra, dec, size_arcsec=20.0, pixels=200):
    """A VIS image of the position from its DR1 mosaic, as a PNG: asinh-stretched, north up, east left."""
    from astropy.io import fits
    from PIL import Image

    r = requests.get(CUTOUT, params={"FILEPATH": file_path, "POS": f"CIRCLE,{ra},{dec},{size_arcsec / 2 / 3600}"},
                     timeout=TIMEOUT)
    r.raise_for_status()
    with fits.open(io.BytesIO(r.content)) as hdul:
        img = np.asarray(next(h.data for h in hdul if h.data is not None), dtype=float)
    img = np.nan_to_num(img, nan=0.0)
    lo, hi = np.percentile(img, [1, 99.7])
    sky = np.median(img)
    scale = max(hi - sky, 1e-9) / 10
    v = np.arcsinh((img - sky) / scale) / np.arcsinh((hi - sky) / scale)
    v = np.clip(v, max(np.arcsinh((lo - sky) / scale) / np.arcsinh((hi - sky) / scale), 0) - 0.02, 1)
    v = (v - v.min()) / max(v.max() - v.min(), 1e-9)
    im = Image.fromarray((np.flipud(v) * 255).astype(np.uint8)).resize((pixels, pixels), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _lens_table():
    global _lenses
    with _lens_lock:
        if _lenses and time.time() - _lenses[0] < LENSES_MAX_AGE:
            return _lenses[1]
        fresh = LENSES_FILE.exists() and time.time() - LENSES_FILE.stat().st_mtime < LENSES_MAX_AGE
        if not fresh:
            try:
                r = requests.get(LENSES_URL, timeout=TIMEOUT)
                r.raise_for_status()
                if r.text.count("\n") > 100 and not r.text.lstrip().startswith("<"):
                    LENSES_FILE.write_text(r.text)
            except requests.RequestException:
                if not LENSES_FILE.exists():
                    raise
        df = pd.read_csv(LENSES_FILE, header=None, names=["ra", "dec", "name", "radius_arcsec"])
        _lenses = (time.time(), df)
        return df


def lenses(ra, dec):
    """The Euclid DR1 strong lenses whose own match radius (Lasair's, 2-10") reaches the position."""
    df = _lens_table()
    near = df[(abs(df["dec"] - dec) < 0.01) & (abs((df["ra"] - ra + 180) % 360 - 180) * math.cos(math.radians(dec)) < 0.01)]
    out = []
    for r in near.itertuples():
        e = ((r.ra - ra + 180) % 360 - 180) * math.cos(math.radians(dec)) * 3600
        n = (r.dec - dec) * 3600
        sep = math.hypot(e, n)
        if sep <= r.radius_arcsec:
            out.append({"name": r.name, "ra": float(r.ra), "dec": float(r.dec), "sep": round(sep, 2),
                        "d_east": round(e, 2), "d_north": round(n, 2), "radius_arcsec": float(r.radius_arcsec),
                        "catalog": "Euclid DR1 strong lenses (ECLIPSE, via Lasair)", "url": LENSES_PAGE})
    return sorted(out, key=lambda x: x["sep"])
