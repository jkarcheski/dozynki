"""The home page's "download everything": one zip of a labeler's objects by their latest label, holding whichever
parts they ticked. Everything comes from the cache; nothing is fetched (a bulk download would otherwise ask every
broker about every object it hasn't seen yet), so an object missing a source just has nothing for it.

Tables are CSV, tab-separated .txt or Parquet; the raw cached payloads are JSON Lines, one object per line, exactly as
cached (catalog and broker formats differ, so they aren't flattened).
"""

import csv
import io
import json
import re
import textwrap
import zipfile

from . import assemble, db, switches, tns
from .export import HOST_COLUMNS, _broker_summary, host_columns
from .labels import CLASS_BY_KEY

# Labelers' free-text notes are private and never go in a download (nor in app.py's or export.py's).
OBJECT_COLUMNS = ["object_id", "antares_locus", "ra", "dec", "n_det", "last_mag", "last_band", "last_mjd", "klass",
                  "alt_classes", "subclass", "confidence", "flags", "phase", "labeled_at"]
LIGHT_CURVE_COLUMNS = ["survey", "kind", "band", "mjd", "diff_flux", "diff_flux_err", "mag", "mag_err", "lim_mag",
                       "sci_mag", "sci_mag_err", "sci_mag_approx", "snr", "reliability", "ra", "dec", "pos_err_arcsec",
                       "is_negative", "pixel_flags", "dipole_chi2", "trail_length", "alert_id"]
LIGHT_CURVE_EXPORT_COLUMNS = ["object_id", "source"] + LIGHT_CURVE_COLUMNS

# What each kind of light-curve point is, for the README: (source, survey, kind) -> description
PROVENANCE = {
    ("antares", "lsst", "detection"):
        "LSST alert detections (DIASources), from the alerts as ANTARES serves them. Rubin's alert pipeline "
        "subtracts a template, detects sources at 5 sigma or more on the difference image, and measures each with "
        "a PSF fit there: diff_flux and diff_flux_err (nJy). These are detections only, not forced photometry, so "
        "nights without a detection have no row. mag and mag_err are computed here from diff_flux (AB; empty when "
        "the flux is negative); lim_mag is the 5-sigma magnitude from diff_flux_err; sci_mag is the alert's "
        "science-image flux at the same position (the source's total brightness, host light included).",
    ("antares", "ztf", "detection"):
        "ZTF alert detections, from ANTARES: the alert's PSF-fit magnitude on the difference image (mag = magpsf, "
        "AB). diff_flux is converted here from that magnitude into nJy, negative for negative subtractions "
        "(is_negative). sci_mag, when present, is an approximation (sci_mag_approx): ZTF's reference-image "
        "magnitude of the nearest source plus the difference flux, only when that source is the object itself.",
    ("antares", "ztf", "upper_limit"):
        "ZTF non-detections, from ANTARES: epochs ZTF observed without detecting anything; lim_mag is the "
        "difference image's 5-sigma limiting magnitude. No flux.",
    ("alerce", "ztf", "detection"):
        "ZTF alert detections, from ALeRCE (used when ANTARES had no locus for the object); the same quantities as "
        "the ANTARES ZTF detections.",
    ("alerce", "ztf", "upper_limit"):
        "ZTF non-detections, from ALeRCE; lim_mag as above.",
    ("babamul", "lsst", "forced"):
        "LSST forced photometry, from Babamul: PSF flux measured at the object's position on each difference "
        "image, whether or not anything was detected (diff_flux in nJy, converted from Babamul's zero point).",
    ("babamul", "ztf", "forced"):
        "ZTF forced photometry, from Babamul: PSF flux at the object's position on each ZTF difference image, "
        "detected or not (diff_flux in nJy).",
}

CONTEXT_COLUMNS = ["gal_b", "ecl_lat", "top_host_ls_id", "top_host_d_dlr", "top_host_zphot", "tns_name", "tns_type",
                   "tns_sep_arcsec"]

# raw cached payloads offered as JSON Lines: key -> (cache kind, label, the switch that hides it)
RAW = {
    "antares": ("antares", "ANTARES locus (tags, catalog matches; points are in the light curves)", None),
    "xmatch": ("xmatch", "Crossmatch (Legacy Survey hosts, Gaia, PS1, Milliquas, SIMBAD, NED, ZTF)", None),
    "alerce": ("alerce", "ALeRCE classifiers", "alerce"),
    "fink": ("fink", "Fink scores", "fink"),
    "lasair": ("lasair", "Lasair / Sherlock", "lasair"),
    "tns": ("tns", "TNS matches", None),
    "lsst_details": ("lsst_details", "LSST per-alert details (extendedness, dipole, template flux)", None),
    "archival": ("archival", "Archival ZTF / PS1 (per-band summary once labeled)", "archival"),
}
# YSE PZ is the collaboration's own database (seen through each labeler's login), so nothing from it goes in a
# download: not its matches, its photometry or its classifications. (YSE DR1, the public release, covers 2019-21
# transients; no object here matches one.)
PRIVATE = ("yse",)
TABLES = {
    "objects": "Object table (your latest label, position, last detection)",
    "context": "Context columns in the object table (host, Galactic latitude, TNS, broker classes)",
    "lightcurves": "Light curves (one row per point)",
    "labels": "Your full label history for these objects",
}
PARTS = list(TABLES) + list(RAW)


def options():
    """What the page offers: classes, and the parts with their labels."""
    return {"classes": [{"key": k, "label": c["label"]} for k, c in CLASS_BY_KEY.items()],
            "tables": [{"key": k, "label": v} for k, v in TABLES.items()],
            "raw": [{"key": k, "label": v[1]} for k, v in RAW.items()]}


def _parquet(rows, columns):
    """rows as Parquet bytes. A column holding more than one kind of value (a flag that is sometimes a list,
    sometimes a number) is written as text, since Parquet columns have one type."""
    import pandas as pd  # pandas (and pyarrow under it) only when Parquet is asked for

    df = pd.DataFrame([{k: r.get(k) for k in columns} for r in rows], columns=columns)
    for c in df.columns:
        kinds = {type(v) for v in df[c] if v is not None and v == v}
        mixed = len(kinds) > 1 and not kinds <= {int, float}  # ints beside floats are fine as floats
        if mixed or kinds & {list, dict}:
            df[c] = df[c].map(lambda v: None if v is None or v != v else v if isinstance(v, str) else json.dumps(v, default=str))
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    return buf.getvalue()


def _table(rows, columns, ext):
    if ext == "parquet":
        return _parquet(rows, columns)
    buf = io.StringIO()
    if ext == "txt":
        cell = lambda v: re.sub(r"[\t\r\n]+", " ", "" if v is None else str(v))
        for row in [columns] + [[r.get(k) for k in columns] for r in rows]:
            buf.write("\t".join(cell(v) for v in row) + "\n")
    else:
        w = csv.DictWriter(buf, columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return buf.getvalue()


def _last_detection(antares):
    dets = [p for p in (antares["data"]["points"] if antares else []) if p["kind"] == "detection" and p.get("mag") is not None]
    last = max(dets, key=lambda p: p["mjd"]) if dets else {}
    return {"n_det": len(dets) if antares else None, "last_mag": last.get("mag"), "last_band": last.get("band"),
            "last_mjd": last.get("mjd")}


def light_curve(object_id, raw, labeler, off):
    """The vetter's light curve (archival points aside) from cached sources only, oldest first, each row tagged
    with object_id; [] when ANTARES isn't cached."""
    if not raw.get("antares"):
        return []
    disabled = {"data": {"enabled": False}, "fetched_at": None}
    raw = {k: v for k, v in raw.items() if k not in PRIVATE} | {"yse": disabled, "lasair": raw.get("lasair") or disabled}
    points = assemble.evidence(object_id, switches.hide(raw, off))["points"]
    # forced photometry comes from Babamul; the rest from the ANTARES payload, which is ALeRCE's for a ZTF object
    # ANTARES had no locus for (locus_id None)
    alerts = "antares" if raw["antares"]["data"].get("locus_id") else "alerce"
    return [{"object_id": object_id, "source": "babamul" if p.get("kind") == "forced" else alerts}
            | {k: ";".join(v) if isinstance(v := p.get(k), list) else v for k in LIGHT_CURVE_COLUMNS}
            for p in sorted(points, key=lambda p: p.get("mjd") or 0)]


def provenance(curves):
    """README lines saying where the light-curve points came from and what they are, with counts."""
    groups = {}
    for r in curves:
        key = (r["source"], r["survey"], r["kind"])
        groups[key] = groups.get(key, 0) + 1
    lines = ["Where the light-curve points come from (columns source, survey, kind):"]
    for key in sorted(groups, key=lambda k: (list(PROVENANCE).index(k) if k in PROVENANCE else 99, k)):
        lines += ["", f"  {', '.join(key)}: {groups[key]} points",
                  *textwrap.wrap(PROVENANCE.get(key, "No description for this kind of point."), 100,
                                 initial_indent="    ", subsequent_indent="    ")]
    if not any(k[2] == "forced" for k in groups):
        lines += ["", "  None of these points is forced photometry: LSST and ZTF rows are alert detections (and ZTF",
                  "  non-detections), so a gap in a light curve means no alert, not a measured zero."]
    lines += ["", "  Not included: archival ZTF data releases / Pan-STARRS1 points, and YSE PZ photometry."]
    return lines


def _context(object_id, raw, off):
    xm = ((switches.hide(raw, off).get("xmatch") or {}).get("data")) or {}
    host = (xm.get("host_candidates") or [None])[0] or {}
    match = tns.best((db.cache_get(object_id, "tns") or {}).get("data"))
    out = {"gal_b": (xm.get("context") or {}).get("gal_b"), "ecl_lat": (xm.get("context") or {}).get("ecl_lat"),
           "top_host_ls_id": host.get("ls_id"), "top_host_d_dlr": host.get("d_dlr"),
           "top_host_zphot": host.get("z_phot_median"),
           "tns_name": match and match["name"], "tns_type": match and match.get("type"),
           "tns_sep_arcsec": match and match.get("sep")}
    if raw.get("antares"):
        out |= _broker_summary(switches.hide(raw, off))  # a switched-off broker's columns come out empty
    return out


def objects(labeler, classes, also=False):
    """This labeler's objects whose latest label is one of classes (also: with one of them as a "could also be"
    instead), newest first, without repeats."""
    seen, rows = set(), []
    for k in classes:
        for r in db.labeled_as(labeler, k, also):
            if r["object_id"] not in seen:
                seen.add(r["object_id"])
                rows.append(r)
    return sorted(rows, key=lambda r: r["labeled_at"], reverse=True)


def build(labeler, classes, parts, also=False, ext="csv", at=None):
    """The zip's bytes and a short description of what's in it; with at (when it was asked for, a datetime), each
    table and raw file's name ends in its date, e.g. objects_20261207.csv, and the README gives the exact time."""
    tag = f"_{at:%Y%m%d}" if at else ""
    unknown = (set(classes) - CLASS_BY_KEY.keys()) | (set(parts) - set(PARTS))
    if unknown:
        raise ValueError(f"unknown classes or parts: {', '.join(sorted(unknown))}")
    if not classes or not parts:
        raise ValueError("tick at least one class and one thing to include")
    off = switches.off(labeler)
    objs = objects(labeler, classes, also)
    files, curves, context_cols = {}, [], set()
    raw_lines = {k: [] for k in parts if k in RAW}
    for o in objs:
        oid = o["object_id"]
        raw = assemble._gather(oid)
        o |= _last_detection(raw.get("antares"))
        if "context" in parts:
            ctx = _context(oid, raw, off)
            context_cols |= ctx.keys()
            o |= ctx
        if "lightcurves" in parts:
            curves += light_curve(oid, raw, labeler, off)
        for key, lines in raw_lines.items():
            kind, _, switch = RAW[key]
            if switch in off:
                continue
            hit = db.cache_get(oid, kind)
            if hit is None:
                continue
            data = hit["data"]
            if key == "antares":
                data = {k: v for k, v in data.items() if k != "points"}
            lines.append(json.dumps({"object_id": oid, "fetched_at": hit["fetched_at"], "data": data}, default=str))

    counts = {}

    def add(stem, rows, columns):
        files[f"{stem}{tag}.{ext}"] = _table(rows, columns, ext)
        counts[f"{stem}{tag}.{ext}"] = len(rows)

    if "objects" in parts or "context" in parts:
        extra = [c for c in CONTEXT_COLUMNS if c in context_cols] + sorted(context_cols - set(CONTEXT_COLUMNS))
        add("objects", objs, OBJECT_COLUMNS + extra)
    if "lightcurves" in parts:
        add("lightcurves", curves, LIGHT_CURVE_EXPORT_COLUMNS)
    if "labels" in parts and objs:
        ids = [o["object_id"] for o in objs]
        rows = [r for i in range(0, len(ids), 500)
                for r in db.query(f"SELECT * FROM labels WHERE labeler = ? AND object_id IN ({','.join('?' * len(ids[i:i + 500]))})",
                                  (labeler, *ids[i:i + 500]))]
        rows = [{**r, **host_columns(r["host"])} for r in sorted(rows, key=lambda r: r["id"])]
        add("labels", rows, ["id", "object_id", "phase", "klass", "alt_classes", "subclass", "is_real", "confidence",
                             "flags", "host", *HOST_COLUMNS, "created_at", "app_version"])
    for key, lines in raw_lines.items():
        files[f"raw/{key}{tag}.jsonl"] = "".join(line + "\n" for line in lines)
        counts[f"raw/{key}{tag}.jsonl"] = len(lines)

    skipped = sorted(k for k in raw_lines if RAW[k][2] in off)
    readme = [f"DOZYNKI download: {len(objs)} objects whose latest label by {labeler} is "
              f"{'a could-also-be of ' if also else ''}{', '.join(classes)}."]
    if at:
        readme.append(f"Downloaded {at:%Y-%m-%d %H:%M:%S %Z}".rstrip() + ".")
    readme.append("YSE PZ data (collaboration-only) are left out.")
    readme.append("")
    readme += [f"{name}: {n} rows" for name, n in counts.items()]
    if skipped:
        readme.append(f"Left out because you switched them off: {', '.join(skipped)}")
    if "lightcurves" in parts:
        name = f"lightcurves{tag}.{ext}"
        read = {"csv": f'pd.read_csv("{name}", dtype={{"object_id": str}})',
                "txt": f'pd.read_csv("{name}", sep="\\t", dtype={{"object_id": str}})',
                "parquet": f'pd.read_parquet("{name}")'}[ext]
        readme += ["Light curves: fluxes in nJy, magnitudes AB.", "", *provenance(curves), "",
                   "Light curves are one row per point, keyed by object_id. To read them in Python:", "",
                   "    import pandas as pd",
                   f"    lc = {read}",
                   "    for object_id, points in lc.groupby(\"object_id\"):",
                   "        detections = points[points[\"kind\"] == \"detection\"].sort_values(\"mjd\")",
                   "        print(object_id, len(detections), \"detections in bands\", sorted(detections[\"band\"].unique()))"]
    files["README.txt"] = "\n".join(readme) + "\n"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue(), {"n_objects": len(objs), "files": sorted(files)}
