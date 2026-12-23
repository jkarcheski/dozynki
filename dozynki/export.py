"""Export the training set.

Writes to exports/<timestamp>/:
  labels.csv          every label row (blind and revealed phases)
  objects.csv         one row per object: final label + blind label + broker summaries
  lightcurves.jsonl   one line per object: object_id, label and its normalized photometry, as seen when labeled

Broker classifications are kept in their own columns (prefixed broker_) so they
can be used as features or for bias checks, never mixed into the label.

Run directly:  python -m dozynki.export
"""

import json
from datetime import datetime, timezone

import pandas as pd

from . import assemble, db
from .config import EXPORT_DIR
from .labels import CLASS_BY_KEY

# The label's host as columns: its catalog, id, name, offset and redshift, then one id column per catalog whose entry is
# the same galaxy (host_match_<catalog>), and all of them as JSON. A host saved before matches existed is
# {"catalog": "ls_dr10", "ls_id": ...}.
HOST_MATCH_CATALOGS = ("ls_dr10", "euclid_dr1", "ned", "simbad", "gaia_dr3", "gaia_dr4", "milliquas", "ps1")
HOST_COLUMNS = ["host_catalog", "host_id", "host_name", "host_sep", "host_z", "host_z_kind", "host_hostless",
                *[f"host_match_{c}" for c in HOST_MATCH_CATALOGS], "host_matches"]


def host_columns(host_json):
    out = dict.fromkeys(HOST_COLUMNS)
    h = json.loads(host_json) if isinstance(host_json, str) and host_json else host_json or None
    if not h:
        return out
    if h.get("hostless"):
        out["host_hostless"] = True
        return out
    cat = h.get("catalog") or "ls_dr10"
    z_spec, z_phot = h.get("z_spec"), h.get("z_phot", h.get("z_phot_median"))
    out.update(host_hostless=False, host_catalog=cat, host_id=str(h.get("id") or h.get("ls_id") or "") or None,
               host_name=h.get("name") or (f"LS {h['ls_id']}" if h.get("ls_id") else None), host_sep=h.get("sep"),
               host_z=z_spec if z_spec is not None else z_phot,
               host_z_kind="spec" if z_spec is not None else (h.get("z_kind") or "photo-z") if z_phot is not None else None)
    matches = h.get("matches") or []
    for m in matches:
        if m.get("catalog") in HOST_MATCH_CATALOGS:
            out[f"host_match_{m['catalog']}"] = str(m.get("id"))
    out["host_matches"] = json.dumps([{k: m.get(k) for k in ("catalog", "id", "name", "sep_host", "auto", "z_spec", "z_phot", "z_kind")}
                                      for m in matches])
    return out

def _broker_summary(raw):
    op = assemble.opinions(raw)
    out = {
        "broker_lsst_reliability_mean": op["reliability"]["lsst_mean"],
        "broker_ztf_drb_mean": op["reliability"]["ztf_drb_mean"],
        "broker_antares_tags": json.dumps(op["antares"]["tags"]),
        "broker_babamul_properties": json.dumps((op["babamul"] or {}).get("properties")),
        "broker_babamul_ztf_match": (op["babamul"].get("ztf_match") or {}).get("objectId"),
    }
    for survey in ("lsst", "ztf"):
        for clf, entry in ((op["alerce"] or {}).get(survey) or {}).items():
            out[f"broker_alerce_{survey}_{clf}_top"] = entry["top"]
            out[f"broker_alerce_{survey}_{clf}_probs"] = json.dumps(entry["probs"])
    latest = ((op["fink"] or {}).get("lsst") or {}).get("latest") or {}
    for k in ("cats_class", "cats_score", "snn_sn_vs_others", "early_snia"):
        out[f"broker_fink_lsst_{k}"] = latest.get(k)
    out["broker_lasair_sherlock"] = ((op["lasair"] or {}).get("lsst") or {}).get("classification")
    return out


def run():
    # labelers' free-text notes stay private: never written to an export
    labels = pd.DataFrame(db.query("SELECT * FROM labels ORDER BY id")).drop(columns="notes", errors="ignore")
    if labels.empty:
        return {"error": "no labels yet"}
    queue = pd.DataFrame(db.query("SELECT * FROM queue"))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = EXPORT_DIR / stamp
    out_dir.mkdir(parents=True)

    labels["is_transient"] = labels["klass"].map(lambda k: CLASS_BY_KEY.get(k, {}).get("transient"))
    # primary class plus "could also be" classes; any() over them gives the permissive reading
    # labels made before alt_classes existed have NULL there (NaN in pandas)
    labels["alt_classes"] = labels["alt_classes"].map(lambda a: a if isinstance(a, str) else "[]")
    labels["all_classes"] = [[k, *json.loads(a)] for k, a in zip(labels["klass"], labels["alt_classes"])]
    labels["possibly_real"] = labels["all_classes"].map(lambda ks: any(CLASS_BY_KEY.get(k, {}).get("real") for k in ks))
    labels["possibly_transient"] = labels["all_classes"].map(lambda ks: any(CLASS_BY_KEY.get(k, {}).get("transient") for k in ks))
    labels["all_classes"] = labels["all_classes"].map(json.dumps)
    labels.to_csv(out_dir / "labels.csv", index=False)

    final = labels.groupby("object_id").tail(1).set_index("object_id")
    blind = labels[labels["phase"] == "blind"].groupby("object_id").tail(1).set_index("object_id")
    objects, curves = [], []
    for oid, row in final.iterrows():
        raw = assemble._gather(oid)
        if raw["antares"] is None:
            continue
        ev = assemble.evidence(oid, raw)
        q = queue[queue["object_id"] == oid].iloc[0]
        xm = ev["xmatch"] or {}
        top_host = (xm.get("host_candidates") or [None])[0] or {}
        rec = {
            "object_id": oid,
            "antares_locus": ev["locus_id"],
            "ztf_object_id": ev["ztf_object_id"],
            "ra": ev["ra"],
            "dec": ev["dec"],
            "selection_source": q["source"],
            "selection_params": q["source_params"],
            "label": row["klass"],
            "alt_labels": row["alt_classes"],
            "subclass": row["subclass"],
            "is_real": row["is_real"],
            "is_transient": row["is_transient"],
            "possibly_real": row["possibly_real"],
            "possibly_transient": row["possibly_transient"],
            "confidence": row["confidence"],
            "flags": row["flags"],
            "host": row["host"],
            **host_columns(row["host"]),
            "label_phase": row["phase"],
            "blind_label": blind["klass"].get(oid) if oid in blind.index else None,
            "changed_after_reveal": bool(oid in blind.index and blind.loc[oid, "klass"] != row["klass"]),
            "labeler": row["labeler"],
            "labeled_at": row["created_at"],
            "gal_b": (xm.get("context") or {}).get("gal_b"),
            "ecl_lat": (xm.get("context") or {}).get("ecl_lat"),
            "xm_top_host_ls_id": top_host.get("ls_id"),
            "xm_top_host_d_dlr": top_host.get("d_dlr"),
            "xm_top_host_zphot": top_host.get("z_phot_median"),
            **{f"snap_{k}": ";".join(v) if isinstance(v, list) else v for k, v in json.loads(row["snapshot"] or "{}").items() if k != "fetched_at"},
            **_broker_summary(raw),
        }
        objects.append(rec)
        curves.append({"object_id": oid, "label": row["klass"], "points": ev["points"]})

    objs = pd.DataFrame(objects)
    objs.to_csv(out_dir / "objects.csv", index=False)
    with open(out_dir / "lightcurves.jsonl", "w") as f:
        for c in curves:
            f.write(json.dumps(c, default=str) + "\n")
    return {"dir": str(out_dir), "n_labels": len(labels), "n_objects": len(objs)}


if __name__ == "__main__":
    print(run())
