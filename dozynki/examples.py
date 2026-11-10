"""Example alerts: a hand-picked object or two per kind of source, shown in the Help menu's gallery (tour.js).

The picks live in examples.json, as object IDs with a note on what to look for; edit that file to change them.
They are chosen by sources that don't depend on anyone's labels (a labeled object makes a poor example of what
a labeler should conclude): a TNS spectroscopic type for transients, AGN and variable stars; LSST's own
solar-system association (ss_object_id) for asteroids; a Gaia star or a Milliquas quasar within 1" for stars
and AGN; LSST's reliability score for bogus detections.

`python -m dozynki.examples` prints candidates for every kind from what's cached, best first, to choose from.
gallery() is what /api/examples serves: each pick with its cutouts, a small light curve and its TNS match.
"""

import json
import re
from pathlib import Path
from statistics import median

from . import db, tns

PICKS = Path(__file__).parent / "examples.json"
NEAR = 1.0  # arcsec: a catalog source this close is the object itself

# (key, title, DOZYNKI class, how candidates are found)
KINDS = [
    ("sn_ia", "Type Ia supernova", "transient", "TNS type SN Ia"),
    ("sn_ii", "Type II supernova", "transient", "TNS type SN II, IIP or IIL"),
    ("sn_iin", "Type IIn supernova", "transient", "TNS type SN IIn"),
    ("sn_ibc", "Stripped-envelope supernova", "transient", "TNS type SN Ib, Ic or Ib/c"),
    ("slsn", "Superluminous supernova", "transient", "TNS type SLSN"),
    ("tde", "Tidal disruption event", "transient", "TNS type TDE"),
    ("cv", "Cataclysmic variable", "transient", "TNS type CV or nova"),
    ("agn", "AGN / quasar", "agn", "TNS type AGN, or a Milliquas quasar within 1\""),
    ("star", "Variable star", "star", "TNS type Varstar, or a Gaia star within 1\""),
    ("sso", "Asteroid", "sso", "LSST associated a detection with a known solar-system object"),
    ("bogus", "Bogus detection", "bogus", "LSST's reliability score is under 0.2 for every detection"),
]
TNS_KINDS = {"sn_ia": r"^SN Ia", "sn_ii": r"^SN II[PL]?$", "sn_iin": r"^SN IIn", "sn_ibc": r"^SN I(b|c|b/c)(-|$)",
             "slsn": r"^SLSN", "tde": r"^TDE", "cv": r"^(CV|Nova)", "agn": r"^(AGN|QSO)", "star": r"^Varstar"}


def _payload(object_id, kind):
    hit = db.cache_get(object_id, kind)
    return hit["data"] if hit else None


def _lsst(ant):
    return [p for p in (ant or {}).get("points", []) if p.get("survey") == "lsst" and p.get("kind") == "detection"]


def _thumbs(ant):
    thumbs = (ant or {}).get("thumbs") or {}
    lsst = [v for k, v in thumbs.items() if k.startswith("lsst:")]
    return (lsst or list(thumbs.values()) or [{}])[0]


def _positive(dets):
    """The share of detections brighter than the template. A transient whose template was taken while it was
    bright has negative difference flux throughout, which makes a confusing example."""
    return sum((p.get("diff_flux") or 0) > 0 for p in dets) / len(dets) if dets else 0


def _quality(dets, transient):
    """Detections on more nights over a longer span, mostly reliable (and for a transient, mostly brighter than
    the template), make a clearer example. Nights, not detections: deep fields take dozens a night."""
    if not dets:
        return 0
    mjds = [p["mjd"] for p in dets]
    nights = len({round(m) for m in mjds})
    reliable = sum((p.get("reliability") or 0) > 0.5 for p in dets) / len(dets)
    return (min(nights, 30) * reliable + min(max(mjds) - min(mjds), 100) / 10) * (_positive(dets) if transient else 1)


def _kinds_of(object_id, ant, match, xm):
    """Which kinds an object is a candidate for, by the sources in this module's docstring."""
    out = set()
    if match and match.get("type"):
        out |= {k for k, p in TNS_KINDS.items() if re.match(p, match["type"], re.I)}
    if match:
        return out  # a TNS object is an example of its TNS type only
    dets = _lsst(ant)
    if dets and all(p.get("ss_object_id") for p in dets):  # an object that is only ever the asteroid
        return {"sso"}
    if xm:
        if any(s.get("sep", 99) < NEAR for s in xm.get("milliquas") or []):
            out.add("agn")
        elif any(s.get("sep", 99) < NEAR and s.get("likely_star") for s in xm.get("gaia") or []):
            out.add("star")
    rel = [p["reliability"] for p in dets if p.get("reliability") is not None]
    if len(rel) >= 2 and max(rel) < 0.2:
        out.add("bogus")
    return out


def suggest(per_kind=5):
    """{kind: [(score, object_id, note)]}, the best candidates for each kind among cached objects."""
    matches = tns.cached()
    out = {k: [] for k, *_ in KINDS}
    for r in db.query("SELECT object_id FROM cache WHERE kind = 'antares'"):
        oid = r["object_id"]
        ant = _payload(oid, "antares")
        if not _thumbs(ant):
            continue
        match = matches.get(oid)
        for kind in _kinds_of(oid, ant, match, _payload(oid, "xmatch")):
            dets = _lsst(ant)
            transient = next(k[2] for k in KINDS if k[0] == kind) == "transient"
            score = 1 / (1 + median([p.get("reliability") or 0 for p in dets])) if kind == "bogus" else _quality(dets, transient)
            nights = len({round(p["mjd"]) for p in dets})
            note = f"{match['name']} {match.get('type')}" if match else ""
            out[kind].append((round(score, 1), oid, f"{nights} nights, {_positive(dets):.0%} positive. {note}".strip()))
    return {k: sorted(v, reverse=True)[:per_kind] for k, v in out.items()}


def _curve(ant):
    """The LSST detections as [mjd, difference flux (nJy), band], for the gallery's small light curve. Flux and not
    magnitude, so the negative swings of variable stars, AGN and bad subtractions show."""
    return [[round(p["mjd"], 3), round(p["diff_flux"]), p.get("band")] for p in _lsst(ant) if p.get("diff_flux") is not None]


def pick_ids():
    """The object ids examples.json picks, whose cache the gallery shows (so db.prune_cache keeps it)."""
    data = json.loads(PICKS.read_text()) if PICKS.exists() else {}
    return [p["object_id"] for p in data.get("picks", [])]


def gallery():
    """Every kind with a note or a pick in examples.json, in KINDS order, with what each card shows. A pick this
    install hasn't fetched has no cutouts or light curve here; the vetter fetches it when it's opened."""
    data = json.loads(PICKS.read_text()) if PICKS.exists() else {}
    notes, picks = data.get("notes", {}), data.get("picks", [])
    matches = tns.cached()
    kinds = []
    for key, title, klass, source in KINDS:
        items = []
        for pick in (p for p in picks if p["kind"] == key):
            ant = _payload(pick["object_id"], "antares")
            match = matches.get(pick["object_id"])
            items.append({"object_id": pick["object_id"], "thumbs": _thumbs(ant), "curve": _curve(ant),
                          "tns": tns.summary(match) if match else None})
        if items or key in notes:
            kinds.append({"key": key, "title": title, "klass": klass, "source": source, "note": notes.get(key),
                          "examples": items})
    return kinds


if __name__ == "__main__":
    for kind, rows in suggest().items():
        print(f"\n{kind}")
        for score, oid, note in rows:
            print(f"  {score:6}  {oid}  {note}")
