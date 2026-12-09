"""Confusion matrices between two sets of classifications of the same objects.

A *source* assigns at most one class to each object:
  label:blind:<labeler>          that labeler's first blind label
  label:final:<labeler>          that labeler's latest label (any phase)
  alerce:<survey>:<classifier>   ALeRCE's top class from the cached payload
  fink:lsst:cats                 Fink's CATS broad class for the object's latest alert
  lasair:sherlock                Lasair's Sherlock contextual class
  tns                            the TNS type of the object ANTARES matched it to (tns.py), when TNS has one
  seldon:<version>:<fit>         SELDON's top class from its <fit> (lsst, ztf, yse or all) by model <version>
                                 (config.SELDON_VERSION); run on request or by seldon_batch.py, so only on some objects

Each source keeps its own class names (ALeRCE says "SN", not "transient"), so the
matrix need not be square. Agreement is decided after mapping both sides onto the
DOZYNKI taxonomy (labels.py) with ALERCE_CLASSES, FINK_CATS_CLASSES, SHERLOCK_CLASSES or tns.TNS_TYPES, or onto a coarser
grouping: real vs not real, or transient vs not transient. The subclass view compares
transient subclasses of objects both sources call transient. Classes that do not map
("unsure", unknown ALeRCE classes, unclassified TNS objects) are left out and counted.

Only objects both sources classify are compared. Like evaluate.py, only the
uniform random sample is used unless all_sources is set, so agreement rates
estimate the LSST stream within the sampling filters.
"""

import json
from collections import Counter

from . import db, tns
from .brokers import seldon
from .evaluate import population_ids, wilson
from .labels import CLASS_BY_KEY, CLASSES, TRANSIENT_SUBCLASSES

# ALeRCE classes -> DOZYNKI classes. Stamp classifiers first; satellites are not
# astrophysical, so for real/bogus purposes they count with the artifacts. Then the
# ZTF light-curve classifiers: CV/nova, TDE and microlensing are DOZYNKI transients,
# YSOs count as variable stars, and "Stochastic" (AGN, YSO and CVs together) maps to nothing.
ALERCE_CLASSES = {
    "bogus": "bogus", "satellite": "bogus", "asteroid": "sso", "VS": "star", "AGN": "agn", "SN": "transient",
    **dict.fromkeys(["SNIa", "SNIbc", "SNII", "SNIIn", "SESN", "SLSN", "TDE", "CV/Nova", "Microlensing", "Transient"], "transient"),
    **dict.fromkeys(["QSO", "Blazar"], "agn"),
    **dict.fromkeys(["CEP", "DSCT", "E", "EA", "EB/EW", "LPV", "RRL", "RRLab", "RRLc", "RSCVn", "Periodic-Other", "Periodic", "YSO"], "star"),
}
# ALeRCE transient classes -> DOZYNKI transient subclasses; the generic "SN" and "Transient" say nothing finer.
ALERCE_SUBCLASSES = {
    **dict.fromkeys(["SNIa", "SNIbc", "SNII", "SNIIn", "SESN", "SLSN"], "sn_like"),
    "TDE": "nuclear", "CV/Nova": "cv_nova", "Microlensing": "fast",
}
# Fink CATS broad classes (brokers/fink.py) -> DOZYNKI classes. "Non-periodic" is mostly AGN but not only;
# "Long" (SLSN, TDE, ...) says nothing about the transient subclass.
FINK_CATS_CLASSES = {"SN-like": "transient", "Fast": "transient", "Long": "transient", "Periodic": "star", "Non-periodic": "agn"}
FINK_CATS_SUBCLASSES = {"SN-like": "sn_like", "Fast": "fast"}
# Sherlock classes (brokers/lasair.py) -> DOZYNKI classes. Its SN only means "near a galaxy, off the nucleus",
# so it gets no subclass; NT is a nuclear transient (could be AGN); ORPHAN and UNCLEAR map to nothing.
SHERLOCK_CLASSES = {"SN": "transient", "NT": "transient", "CV": "transient", "AGN": "agn", "VS": "star", "BS": "star"}
SHERLOCK_SUBCLASSES = {"NT": "nuclear", "CV": "cv_nova"}
# SELDON's classes (ELAsTiCC's, brokers/seldon.py) are all transients: it was trained on nothing else, so it can
# only agree with a transient label. ILOTs (intermediate-luminosity optical transients) are the fast ones.
SELDON_SUBCLASSES = {**dict.fromkeys(["SNIa", "SNIax", "SNII", "SNIIb", "SNIIn", "SNIb/c", "SLSN", "PISN"], "sn_like"),
                     "ILOT": "fast"}

VIEWS = {
    "class": None,
    "real": lambda k: {True: "real", False: "not real"}.get(CLASS_BY_KEY[k]["real"]),
    "transient": lambda k: {True: "transient", False: "not transient"}.get(CLASS_BY_KEY[k]["transient"]),
    "subclass": None,  # the entry's transient subclass, not a function of its class (_category)
}
VIEW_ORDER = {"real": ["real", "not real"], "transient": ["transient", "not transient"],
              "subclass": [s["key"] for s in TRANSIENT_SUBCLASSES]}
CLASS_ORDER = [c["key"] for c in CLASSES]
# "unsure" is a label but not a class anything can agree with
MAPPABLE = {c["key"] for c in CLASSES if c["real"] is not None}


def sources():
    out = []
    for r in db.query("SELECT labeler, COUNT(DISTINCT object_id) n, SUM(phase = 'blind') n_blind FROM labels GROUP BY labeler"):
        who = r["labeler"] or "anonymous"
        out.append({"id": f"label:blind:{who}", "label": f"{who} · first blind", "kind": "label", "n": r["n_blind"]})
        out.append({"id": f"label:final:{who}", "label": f"{who} · latest", "kind": "label", "n": r["n"]})
    seen = Counter()
    versions = {}
    for r in db.query("SELECT payload FROM cache WHERE kind = 'alerce'"):
        data = json.loads(r["payload"])
        for survey in ("lsst", "ztf"):
            for clf, entry in (data.get(survey) or {}).items():
                seen[(survey, clf)] += 1
                versions.setdefault((survey, clf), set()).add(str(entry.get("version")))
    for (survey, clf), n in sorted(seen.items()):
        out.append({"id": f"alerce:{survey}:{clf}", "label": f"ALeRCE {survey.upper()} · {clf}", "kind": "alerce", "n": n,
                    "versions": sorted(versions[(survey, clf)])})
    n = sum(bool(_fink_latest(r["payload"]).get("cats_class"))
            for r in db.query("SELECT payload FROM cache WHERE kind = 'fink'"))
    if n:
        out.append({"id": "fink:lsst:cats", "label": "Fink LSST · CATS (latest alert)", "kind": "fink", "n": n})
    n = sum(bool(((json.loads(r["payload"]).get("lsst") or {}).get("classification")))
            for r in db.query("SELECT payload FROM cache WHERE kind = 'lasair'"))
    if n:
        out.append({"id": "lasair:sherlock", "label": "Lasair · Sherlock", "kind": "lasair", "n": n})
    for version, fits in _seldon_counts().items():
        for fit, n in fits.items():
            out.append({"id": f"seldon:{version}:{fit}", "label": f"SELDON {version} · {seldon.SOURCES.get(fit, fit)}",
                        "kind": "seldon", "n": n, "versions": [version]})
    matched = tns.cached()
    if matched:
        n = sum(bool(m.get("type")) for m in matched.values())
        out.append({"id": "tns", "label": "TNS type (ANTARES match)", "kind": "tns", "n": n, "n_matched": len(matched)})
    return out


def load(source):
    """{object_id: {"cls": native class, "mapped": DOZYNKI class or None, "alt": [...], "p": prob}}"""
    kind, a, b = (source.split(":", 2) + ["", ""])[:3]
    if kind == "label":
        if a == "blind":
            sql = "SELECT * FROM labels WHERE id IN (SELECT MIN(id) FROM labels WHERE phase = 'blind' AND labeler IS ? GROUP BY object_id)"
        elif a == "final":
            sql = "SELECT * FROM labels WHERE id IN (SELECT MAX(id) FROM labels WHERE labeler IS ? GROUP BY object_id)"
        else:
            raise ValueError(f"unknown label phase {a!r}")
        return {r["object_id"]: {"cls": r["klass"], "mapped": r["klass"] if r["klass"] in MAPPABLE else None,
                                 "subclass": r["subclass"], "alt": json.loads(r.get("alt_classes") or "[]"), "p": None}
                for r in db.query(sql, (b,))}
    if kind == "alerce":
        out = {}
        for r in db.query("SELECT object_id, payload FROM cache WHERE kind = 'alerce'"):
            entry = (json.loads(r["payload"]).get(a) or {}).get(b)
            if entry and entry.get("top"):
                top = entry["top"]
                out[r["object_id"]] = {"cls": top, "mapped": ALERCE_CLASSES.get(top), "subclass": ALERCE_SUBCLASSES.get(top),
                                       "alt": [], "p": entry["probs"].get(top), "probs": entry["probs"]}
        return out
    if kind == "fink":
        out = {}
        for r in db.query("SELECT object_id, payload FROM cache WHERE kind = 'fink'"):
            latest = _fink_latest(r["payload"])
            top = latest.get("cats_class")
            if top:
                out[r["object_id"]] = {"cls": top, "mapped": FINK_CATS_CLASSES.get(top), "subclass": FINK_CATS_SUBCLASSES.get(top),
                                       "alt": [], "p": latest.get("cats_score"), "probs": {top: latest.get("cats_score")}}
        return out
    if kind == "lasair":
        out = {}
        for r in db.query("SELECT object_id, payload FROM cache WHERE kind = 'lasair'"):
            top = (json.loads(r["payload"]).get("lsst") or {}).get("classification")
            if top:
                out[r["object_id"]] = {"cls": top, "mapped": SHERLOCK_CLASSES.get(top), "subclass": SHERLOCK_SUBCLASSES.get(top),
                                       "alt": [], "p": None}
        return out
    if kind == "tns":
        out = {}
        for oid, m in tns.cached().items():
            klass, subclass = tns.tns_class(m.get("type"))
            out[oid] = {"cls": m.get("type") or "unclassified", "mapped": klass if klass in MAPPABLE else None,
                        "subclass": subclass, "alt": [], "p": None, "tns": m["name"]}
        return out
    if kind == "seldon":
        out = {}
        for oid, fits in _seldon_fits(a).items():
            probs = ((fits.get(b) or {}).get("result") or {}).get("classes") or {}
            if probs:
                top = max(probs, key=probs.get)
                out[oid] = {"cls": top, "mapped": "transient", "subclass": SELDON_SUBCLASSES.get(top),
                            "alt": [], "p": probs[top], "probs": probs}
        return out
    raise ValueError(f"unknown source {source!r}")


def _seldon_fits(version=None):
    """{version: {object_id: {fit: ...}}}, or with version only its {object_id: {fit: ...}}. An object fitted for
    more than one labeler (each with their own YSE PZ photometry) counts its latest fits."""
    out = {}
    rows = db.query("SELECT object_id, kind, payload FROM cache WHERE kind LIKE ? ORDER BY fetched_at",
                    (f"seldon@{version}:%" if version else "seldon@%",))
    for r in rows:
        v = r["kind"][len("seldon@"):].split(":", 1)[0]
        out.setdefault(v, {})[r["object_id"]] = json.loads(r["payload"]).get("fits") or {}
    return out.get(version, {}) if version else out


def _seldon_counts():
    """{version: {fit: objects it gave classes for}}, fits in seldon.SOURCES' order."""
    out = {}
    for version, objects in sorted(_seldon_fits().items()):
        n = Counter(fit for fits in objects.values() for fit, f in fits.items() if (f.get("result") or {}).get("classes"))
        out[version] = {fit: n[fit] for fit in seldon.SOURCES if n[fit]}
    return out


def _fink_latest(payload):
    return ((json.loads(payload).get("lsst") or {}).get("latest")) or {}


def _order(keys, mapped):
    """Native classes in taxonomy order of what they map to, unmapped last."""
    rank = lambda k: (CLASS_ORDER.index(mapped[k]) if mapped.get(k) in CLASS_ORDER else len(CLASS_ORDER), k)
    return sorted(keys, key=rank)


def _category(view, entry):
    """What an entry counts as in a view: its DOZYNKI class, a coarser group of it, or its transient subclass."""
    if entry["mapped"] is None:
        return None
    if view == "class":
        return entry["mapped"]
    if view == "subclass":
        return entry["subclass"] if entry["mapped"] == "transient" else None
    return VIEWS[view](entry["mapped"])


def kappa(pairs):
    """Cohen's kappa for a list of (ref, comp) category pairs."""
    n = len(pairs)
    if not n:
        return None
    po = sum(r == c for r, c in pairs) / n
    rc, cc = Counter(r for r, _ in pairs), Counter(c for _, c in pairs)
    pe = sum(rc[k] * cc[k] for k in rc) / (n * n)
    return None if pe == 1 else (po - pe) / (1 - pe)


def compare(ref, comp, view="class", min_prob=0.0, include_alt=False, all_sources=False, object_list=None, vetted=None,
            survey="lsst"):
    if view not in VIEWS:
        raise ValueError(f"view must be one of {list(VIEWS)}")
    R, C = load(ref), load(comp)
    ids = population_ids(all_sources, object_list, vetted, survey)
    in_pop = lambda oid: oid in ids
    excluded = Counter()
    excluded["only in reference"] = sum(1 for o in R if o not in C and in_pop(o))
    excluded["only in compared"] = sum(1 for o in C if o not in R and in_pop(o))

    def key(entry):
        """Matrix row/column key and the category agreement is judged on."""
        cat = _category(view, entry)
        return (entry["cls"] if view == "class" else cat), cat

    objects = []
    for oid in sorted(set(R) & set(C)):
        if not in_pop(oid):
            continue
        r, c = R[oid], C[oid]
        for side, e in (("reference", r), ("compared", c)):
            if _category(view, e) is None:
                why = "transient, no subclass" if view == "subclass" and e["mapped"] == "transient" else e["cls"]
                excluded[f"{why} ({side})"] += 1
                break
        else:
            if any(e["p"] is not None and e["p"] < min_prob for e in (r, c)):
                excluded[f"top probability < {min_prob:g}"] += 1
                continue
            (rk, rcat), (ck, ccat) = key(r), key(c)
            if view == "subclass":
                alts, calt = {rcat}, {ccat}  # "could also be" names classes, not subclasses
            else:
                alts = {r["mapped"], *r["alt"]} & MAPPABLE if include_alt else {r["mapped"]}
                calt = {c["mapped"], *c["alt"]} & MAPPABLE if include_alt else {c["mapped"]}
                if view != "class":
                    alts, calt = {VIEWS[view](a) for a in alts}, {VIEWS[view](a) for a in calt}
            objects.append({"object_id": oid, "row": rk, "col": ck, "ref_cat": rcat, "comp_cat": ccat,
                            "agree": rcat == ccat, "agree_alt": bool(alts & calt),
                            "ref_subclass": r["subclass"], "ref_alt": r["alt"], "comp_alt": c["alt"],
                            "ref_p": r["p"], "comp_p": c["p"], "comp_probs": c.get("probs"), "ref_probs": r.get("probs")})
    if not objects:
        raise ValueError("no objects classified by both sources")

    if view == "class":
        rmap = {o["row"]: o["ref_cat"] for o in objects}
        cmap = {o["col"]: o["comp_cat"] for o in objects}
        rows, cols = _order(rmap, rmap), _order(cmap, cmap)
        cats = [k for k in CLASS_ORDER if k in set(rmap.values()) | set(cmap.values())]
    else:
        rows = cols = cats = [k for k in VIEW_ORDER[view] if any(k in (o["row"], o["col"]) for o in objects)]
        rmap = cmap = {k: k for k in cats}
    matrix = [[sum(o["row"] == r and o["col"] == c for o in objects) for c in cols] for r in rows]

    n = len(objects)
    agree = sum(o["agree"] for o in objects)
    per_class = {}
    for k in cats:
        tp = sum(o["ref_cat"] == k and o["comp_cat"] == k for o in objects)
        n_ref = sum(o["ref_cat"] == k for o in objects)
        n_comp = sum(o["comp_cat"] == k for o in objects)
        rec, prec = wilson(tp, n_ref), wilson(tp, n_comp)
        f1 = 2 * tp / (n_ref + n_comp) if n_ref + n_comp else None
        per_class[k] = {"n_ref": n_ref, "n_comp": n_comp, "tp": tp, "f1": f1,
                        "recall": {"value": rec[0], "ci95": list(rec[1:]), "k": tp, "n": n_ref},
                        "precision": {"value": prec[0], "ci95": list(prec[1:]), "k": tp, "n": n_comp}}
    acc = wilson(agree, n)
    acc_alt = wilson(sum(o["agree_alt"] for o in objects), n)
    return {
        "ref": ref, "comp": comp, "view": view,
        "rows": rows, "cols": cols, "row_maps_to": rmap, "col_maps_to": cmap, "matrix": matrix,
        "n": n,
        "accuracy": {"value": acc[0], "ci95": list(acc[1:]), "k": agree, "n": n},
        "accuracy_alt": {"value": acc_alt[0], "ci95": list(acc_alt[1:]), "k": sum(o["agree_alt"] for o in objects), "n": n},
        "kappa": kappa([(o["ref_cat"], o["comp_cat"]) for o in objects]),
        "per_class": per_class,
        "excluded": {k: v for k, v in excluded.items() if v},
        "objects": objects,
    }


def summary(ref, **kw):
    """Agreement of every other source with the reference."""
    out = []
    for s in sources():
        if s["id"] == ref:
            continue
        try:
            r = compare(ref, s["id"], **kw)
        except ValueError:
            out.append({"id": s["id"], "label": s["label"], "n": 0})
            continue
        out.append({"id": s["id"], "label": s["label"], "n": r["n"], "accuracy": r["accuracy"],
                    "accuracy_alt": r["accuracy_alt"], "kappa": r["kappa"]})
    return out


# ---------- SELDON's redshift against a measured one ----------
#
# SELDON infers a redshift from the light curve alone (trained on ELAsTiCC's simulated redshifts). Here it is set
# against what is measured: TNS's spec-z of the transient, TNS's host redshift, the Legacy Survey host's spec-z or
# its photo-z. The host is the best-ranked Legacy Survey candidate within HOST_MAX_DDLR (as the vetter picks it on
# its own), not a host a labeler picked. Scores are in dz = (z_SELDON - z_ref) / (1 + z_ref), as photo-z papers
# give them: the median (bias), the NMAD (1.4826 x median absolute deviation, robust scatter), the share with
# |dz| > OUTLIER, and how often z_ref falls inside SELDON's own 68% range (68% if its uncertainty were right).

REDSHIFT_REFS = {
    "spec": "spec-z (TNS, else TNS host, else LS host)",
    "tns": "TNS spec-z",
    "tns_host": "TNS host spec-z",
    "host_spec": "Legacy Survey host spec-z",
    "host_phot": "Legacy Survey host photo-z",
}
HOST_MAX_DDLR = 4  # the vetter's AUTO_HOST_MAX_DDLR
OUTLIER = 0.15
POINT_BINS = ((0, 10), (10, 30), (30, 100), (100, None))
#: which fits to keep, by seldon.fit_grade: a redshift from a curve that misses the data says little
GRADE_FILTERS = {"any": None, "good_fair": {"good", "fair"}, "good": {"good"}}
GRADES = ("good", "fair", "poor", None)


def _pos(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def reference_redshifts(object_id):
    """{tns, tns_host, host_spec, host_phot: z or None} from the object's cached TNS match and crossmatch."""
    from . import crossmatch  # noqa: F401 - registers the reader that expands a cached crossmatch
    t = db.cache_get(object_id, "tns")
    m = tns.best(t["data"]) if t else None
    x = db.cache_get(object_id, "xmatch")
    hosts = ((x or {}).get("data") or {}).get("host_candidates") or []
    host = hosts[0] if hosts and hosts[0].get("d_dlr") is not None and hosts[0]["d_dlr"] <= HOST_MAX_DDLR else None
    return {"tns": _pos((m or {}).get("redshift")), "tns_host": _pos((m or {}).get("host_redshift")),
            "host_spec": _pos((host or {}).get("z_spec")), "host_phot": _pos((host or {}).get("z_phot_median")),
            "tns_name": (m or {}).get("name"), "tns_type": (m or {}).get("type")}


def _ref(refs, reference):
    if reference == "spec":
        for k in ("tns", "tns_host", "host_spec"):
            if refs[k]:
                return refs[k], k
        return None, None
    return refs[reference], reference


def redshift_stats(rows):
    """Bias, NMAD, outlier share and 68%-coverage of rows' dz, or {"n": 0}."""
    if not rows:
        return {"n": 0}
    import numpy as np
    d = np.array([r["dz"] for r in rows])
    inside = sum(r["lo"] is not None and r["hi"] is not None and r["lo"] <= r["ref"] <= r["hi"] for r in rows)
    outliers = int((np.abs(d) > OUTLIER).sum())
    out_ci, in_ci = wilson(outliers, len(rows)), wilson(inside, len(rows))
    return {"n": len(rows), "bias": float(np.median(d)), "nmad": float(1.4826 * np.median(np.abs(d - np.median(d)))),
            "outliers": {"value": out_ci[0], "ci95": list(out_ci[1:]), "k": outliers, "n": len(rows)},
            "in68": {"value": in_ci[0], "ci95": list(in_ci[1:]), "k": inside, "n": len(rows)},
            "median_ref": float(np.median([r["ref"] for r in rows])), "median_seldon": float(np.median([r["z"] for r in rows]))}


def redshifts(version=None, fit="all", reference="spec", all_sources=False, object_list=None, vetted=None, survey="lsst",
              grade="any"):
    """Every fitted object with both SELDON's redshift (its <fit> fit by <version>) and a reference one, with
    scores overall, by fit grade, by points fitted and by latest label. grade keeps only fits graded so
    (GRADE_FILTERS; seldon.fit_grade: how well the fitted curve goes through the detections); the by-grade
    table always shows every grade."""
    from . import config
    from .evaluate import truth_labels
    if reference not in REDSHIFT_REFS:
        raise ValueError(f"reference must be one of {list(REDSHIFT_REFS)}")
    if grade not in GRADE_FILTERS:
        raise ValueError(f"grade must be one of {list(GRADE_FILTERS)}")
    versions = list(_seldon_counts())
    version = version or (config.SELDON_VERSION if config.SELDON_VERSION in versions else (versions[-1] if versions else None))
    ids = population_ids(all_sources, object_list, vetted, survey)
    labels = truth_labels("final")
    rows, n_fitted = [], 0
    for oid, fits in (_seldon_fits(version) if version else {}).items():
        res = (fits.get(fit) or {}).get("result") or {}
        sz = res.get("redshift") or {}
        if oid not in ids or not _pos(sz.get("z")):
            continue
        n_fitted += 1
        refs = reference_redshifts(oid)
        ref, source = _ref(refs, reference)
        if not ref:
            continue
        quality = (fits.get(fit) or {}).get("quality")
        rows.append({"object_id": oid, "z": sz["z"], "lo": sz.get("lo"), "hi": sz.get("hi"), "ref": ref, "ref_source": source,
                     "dz": (sz["z"] - ref) / (1 + ref), "n_points": res.get("n_given"), "chi2": res.get("chi2_per_point"),
                     "quality": quality, "grade": seldon.fit_grade(quality),
                     "klass": (labels.get(oid) or {}).get("klass"), "tns_name": refs["tns_name"], "tns_type": refs["tns_type"]})
    rows.sort(key=lambda r: -abs(r["dz"]))
    by_grade = [{"label": g or "not graded", "grade": g, **redshift_stats([r for r in rows if r["grade"] == g])} for g in GRADES]
    keep = GRADE_FILTERS[grade]
    if keep:
        rows = [r for r in rows if r["grade"] in keep]
    by_points = [{"label": f"{lo}–{hi - 1} points" if hi else f"{lo}+ points",
                  **redshift_stats([r for r in rows if r["n_points"] is not None and lo <= r["n_points"] < (hi or 10**9)])}
                 for lo, hi in POINT_BINS]
    by_label = [{"label": k or "unlabeled", **redshift_stats([r for r in rows if r["klass"] == k])}
                for k in sorted({r["klass"] for r in rows}, key=lambda k: (CLASS_ORDER.index(k) if k in CLASS_ORDER else 99, k or ""))]
    return {"version": version, "versions": versions, "fit": fit, "fits": seldon.SOURCES, "reference": reference,
            "references": REDSHIFT_REFS, "outlier": OUTLIER, "n_fitted": n_fitted, "stats": redshift_stats(rows),
            "grade": grade, "grade_filters": list(GRADE_FILTERS), "grade_cuts": {"good": seldon.GOOD_MED_R, "poor": seldon.POOR_MED_R},
            "by_grade": by_grade, "by_points": by_points, "by_label": by_label, "objects": rows}
