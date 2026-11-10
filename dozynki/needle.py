"""The needle in the haystack: the catalog or TNS match that makes a transient label a find (app.py, on the
first transient label of an object; harvest.js celebrates it).

A catalog match counts when it lies within SAME_SOURCE_ARCSEC of the object (as in the vetter's source
classes, static/app.js). Rare transients (TDEs and novae) come first.
"""

import re

SAME_SOURCE_ARCSEC = 1.0

TNS_NAME = re.compile(r"^(SN|AT)\s?\d{4}[a-z]+", re.I)
SIMBAD_TRANSIENT = {"SN*", "SN", "No*", "Transient", "ev"}
# Rare transients a catalog has typed: tidal disruption events and novae.
SIMBAD_RARE = {"TDE", "No*"}
NED_RARE = {"TDE", "Nova"}
TNS_RARE = re.compile(r"^(TDE|Nova)", re.I)  # TNS types "TDE", "TDE-H", "TDE-He", "Nova", ...


def _near(rows):
    return [r for r in rows or [] if r.get("sep") is not None and r["sep"] <= SAME_SOURCE_ARCSEC]


def needle(xm, tns=()):
    """The catalog match that makes a transient a find, rare ones first: {kind, name, type} or None."""
    simbad = [(r.get("main_id"), r.get("otype")) for r in _near(xm.get("simbad"))]
    ned = [(r.get("name"), r.get("type")) for r in _near(xm.get("ned"))]
    for t in tns:
        if TNS_RARE.match(t["type"] or ""):
            return {"kind": "rare", "name": t["name"], "type": t["type"]}
    for name, kind in simbad + ned:
        if kind in SIMBAD_RARE | NED_RARE:
            return {"kind": "rare", "name": name, "type": kind}
    for t in tns:
        return {"kind": "transient", "name": t["name"], "type": t["type"] or "TNS"}
    for name, kind in simbad:
        if TNS_NAME.match(str(name)) or kind in SIMBAD_TRANSIENT:
            return {"kind": "transient", "name": name, "type": kind}
    for name, kind in ned:
        if TNS_NAME.match(str(name)) or kind in ("SN", "Nova"):
            return {"kind": "transient", "name": name, "type": kind}
    return None
