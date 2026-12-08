"""The home page's download panel: one zip of the ticked classes and parts, from the cache only."""

import csv
import io
import json
import zipfile
from datetime import date

from fastapi.testclient import TestClient

from dozynki import bundle, db
from dozynki.app import LABELER, app


def _label(oid, klass, alts=()):
    db.add_label({"object_id": oid, "phase": "blind", "klass": klass, "alt_classes": json.dumps(list(alts)),
                  "labeler": LABELER, "created_at": db.now()})


def _antares(oid, mjds):
    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 1.0, "dec": 2.0, "survey": {}, "tags": ["t"],
                                  "catalogs": [], "catalog_matches": [], "lsst_details": {},
                                  "points": [{"survey": "lsst", "kind": "detection", "mjd": m, "band": "r",
                                              "alert_id": f"lsst:{m}", "ra": 1.0, "dec": 2.0, "diff_flux": 1000.0,
                                              "diff_flux_err": 50.0, "mag": 20.0, "mag_err": 0.1} for m in mjds]})


DAY = f"{date.today():%Y%m%d}"


def _zip(**params):
    r = TestClient(app).get("/api/bundle.zip", params=params)
    assert r.status_code == 200, r.text
    assert f'_{DAY}.zip"' in r.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(r.content))


def _rows(z, name, delimiter=","):
    return list(csv.DictReader(io.StringIO(z.read(name).decode()), delimiter=delimiter))


def test_bundle_has_only_the_ticked_classes_and_parts():
    _label("bd_agn", "agn")
    _antares("bd_agn", [60001.0, 60000.0])
    db.cache_put("bd_agn", "alerce", {"lsst": {}})
    _label("bd_star", "star")
    _antares("bd_star", [60002.0])
    _label("bd_sso", "sso")
    z = _zip(classes=["agn", "star"], parts=["objects", "lightcurves", "alerce", "antares"])
    assert set(z.namelist()) == {f"objects_{DAY}.csv", f"lightcurves_{DAY}.csv", f"raw/alerce_{DAY}.jsonl", f"raw/antares_{DAY}.jsonl", "README.txt"}
    ids = {r["object_id"] for r in _rows(z, f"objects_{DAY}.csv")}
    assert {"bd_agn", "bd_star"} <= ids and "bd_sso" not in ids
    lc = [r for r in _rows(z, f"lightcurves_{DAY}.csv") if r["object_id"] == "bd_agn"]
    assert [float(r["mjd"]) for r in lc] == [60000.0, 60001.0]
    alerce = [json.loads(line) for line in z.read(f"raw/alerce_{DAY}.jsonl").decode().splitlines()]
    assert [a["object_id"] for a in alerce if a["object_id"].startswith("bd_")] == ["bd_agn"]  # star has none cached
    ant = next(json.loads(line) for line in z.read(f"raw/antares_{DAY}.jsonl").decode().splitlines() if '"bd_agn"' in line)
    assert "points" not in ant["data"] and ant["data"]["tags"] == ["t"]


def test_bundle_context_columns_labels_and_txt():
    _label("bd_ctx", "transient")
    _label("bd_ctx", "transient")
    _antares("bd_ctx", [60000.0])
    db.cache_put("bd_ctx", "tns", [{"name": "2026abc", "type": "SN Ia", "sep": 0.4}])
    z = _zip(classes=["transient"], parts=["context", "labels"], ext="txt")
    assert f"lightcurves_{DAY}.txt" not in z.namelist()
    row = next(r for r in _rows(z, f"objects_{DAY}.txt", "\t") if r["object_id"] == "bd_ctx")
    assert row["tns_name"] == "2026abc" and row["tns_type"] == "SN Ia"
    assert len([r for r in _rows(z, f"labels_{DAY}.txt", "\t") if r["object_id"] == "bd_ctx"]) == 2


def test_bundle_rejects_nothing_ticked_and_unknown_names():
    c = TestClient(app)
    assert c.get("/api/bundle.zip", params={"classes": ["agn"]}).status_code == 400
    assert c.get("/api/bundle.zip", params={"classes": ["quasar"], "parts": ["objects"]}).status_code == 400
    assert c.get("/api/bundle.zip", params={"classes": ["agn"], "parts": ["secrets"]}).status_code == 400
    assert c.get("/api/bundle/options").json()["classes"][0]["key"]


def test_bundle_tables_as_parquet():
    import pandas as pd

    _label("bd_pq", "bogus")
    _antares("bd_pq", [60000.0, 60001.0])
    z = _zip(classes=["bogus"], parts=["objects", "context", "lightcurves", "labels"], ext="parquet")
    assert {f"objects_{DAY}.parquet", f"lightcurves_{DAY}.parquet", f"labels_{DAY}.parquet"} <= set(z.namelist())
    objs = pd.read_parquet(io.BytesIO(z.read(f"objects_{DAY}.parquet")))
    assert "bd_pq" in set(objs["object_id"]) and "tns_name" in objs.columns
    lc = pd.read_parquet(io.BytesIO(z.read(f"lightcurves_{DAY}.parquet")))
    assert lc[lc["object_id"] == "bd_pq"]["mjd"].tolist() == [60000.0, 60001.0]
    assert lc["mjd"].dtype == "float64"
    readme = z.read("README.txt").decode()
    assert f"lightcurves_{DAY}.parquet: " in readme and f'pd.read_parquet("lightcurves_{DAY}.parquet")' in readme
    assert f"Downloaded {date.today():%Y-%m-%d} " in readme


def test_bundle_leaves_out_yse_pz_and_says_where_points_come_from():
    _label("bd_yse", "transient")
    _antares("bd_yse", [60000.0])
    db.cache_put("bd_yse", f"yse:{LABELER}", {"enabled": True, "found": True, "url": "https://example/yse/2026abc/",
                                              "photometry": [{"mjd": 60000.2, "band": "g", "mag": 19.0}]})
    assert "yse" not in {o["key"] for o in TestClient(app).get("/api/bundle/options").json()["raw"]}
    assert TestClient(app).get("/api/bundle.zip", params={"classes": ["transient"], "parts": ["yse"]}).status_code == 400
    z = _zip(classes=["transient"], parts=["objects", "context", "lightcurves", "labels", *bundle.RAW])
    everything = b"".join(z.read(n) for n in z.namelist())
    assert b"example/yse" not in everything and b"60000.2" not in everything
    rows = [r for r in _rows(z, f"lightcurves_{DAY}.csv") if r["object_id"] == "bd_yse"]
    assert [(r["source"], r["survey"], r["kind"]) for r in rows] == [("antares", "lsst", "detection")]
    readme = z.read("README.txt").decode()
    assert "antares, lsst, detection: " in readme and "not forced photometry" in readme and "YSE PZ" in readme


def test_no_download_carries_label_notes():
    from dozynki import export
    db.add_label({"object_id": "bd_note", "phase": "blind", "klass": "agn", "labeler": LABELER, "created_at": db.now(),
                  "notes": "PRIVATE-NOTE-xyz", "flags": json.dumps(["watch"])})
    db.set_status("bd_note", LABELER, "watch")
    _antares("bd_note", [60000.0])
    c = TestClient(app)
    for url, params in [("/api/labeled/agn.csv", {}), ("/api/transients.csv", {"also": True}),
                        ("/api/watchlist.csv", {}), ("/api/watchlist.txt", {}), ("/api/labeled/agn/lightcurves.csv", {})]:
        r = c.get(url, params=params)
        assert r.status_code == 200 and "PRIVATE-NOTE" not in r.text and "notes" not in r.text.splitlines()[0], url
    for ext in ("csv", "parquet"):
        z = _zip(classes=["agn"], parts=bundle.PARTS, ext=ext)
        assert b"PRIVATE-NOTE" not in b"".join(z.read(n) for n in z.namelist())
