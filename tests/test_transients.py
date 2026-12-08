"""The transient-candidate CSVs: by each labeler's latest label, primary class or a "could also be"."""

import csv
import io
import json
from datetime import date

from fastapi.testclient import TestClient

from dozynki import db
from dozynki.app import LABELER, app


def _label(oid, klass, alts=(), labeler=LABELER):
    db.add_label({"object_id": oid, "phase": "blind", "klass": klass, "alt_classes": json.dumps(list(alts)),
                  "labeler": labeler, "created_at": db.now()})


def _ids(also):
    r = TestClient(app).get("/api/transients.csv", params={"also": also})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    return {row["object_id"] for row in csv.DictReader(io.StringIO(r.text))}


def test_transient_csvs_split_primary_from_could_also_be():
    _label("tr_primary", "transient")
    _label("tr_also", "agn", ["transient"])
    _label("tr_other_alt", "star", ["agn"])
    _label("tr_relabeled", "transient")
    _label("tr_relabeled", "bogus")  # the latest label speaks
    _label("tr_someone_else", "transient", labeler="someone-else")
    mine = {"tr_primary", "tr_also", "tr_other_alt", "tr_relabeled", "tr_someone_else"}  # other tests share the db
    assert _ids(False) & mine == {"tr_primary"}
    assert _ids(True) & mine == {"tr_also"}


def test_transient_txt_is_the_same_table_tab_separated():
    _label("tr_txt", "transient")
    db.add_label({"object_id": "tr_txt", "phase": "blind", "klass": "transient", "notes": "two\tparts\nand a line",
                  "labeler": LABELER, "created_at": db.now()})
    r = TestClient(app).get("/api/transients.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert f'filename="transients_{date.today():%Y%m%d}.txt"' in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text), delimiter="\t"))
    assert any(x["object_id"] == "tr_txt" for x in rows)
    assert "notes" not in rows[0] and "two\tparts" not in r.text and "two parts" not in r.text  # notes stay private
    csv_ids = {x["object_id"] for x in csv.DictReader(io.StringIO(TestClient(app).get("/api/transients.csv").text))}
    assert {x["object_id"] for x in rows} == csv_ids
    assert TestClient(app).get("/api/transients.xlsx").status_code == 422


def test_any_class_downloads_and_unknown_class_is_404():
    _label("cl_agn", "agn")
    _label("cl_star_maybe_agn", "star", ["agn"])
    c = TestClient(app)
    ids = lambda r: {row["object_id"] for row in csv.DictReader(io.StringIO(r.text))}
    r = c.get("/api/labeled/agn.csv")
    assert r.status_code == 200 and f'filename="agn_{date.today():%Y%m%d}.csv"' in r.headers["content-disposition"]
    assert "cl_agn" in ids(r) and "cl_star_maybe_agn" not in ids(r)
    assert "cl_star_maybe_agn" in ids(c.get("/api/labeled/agn.csv", params={"also": True}))
    assert c.get("/api/labeled/quasar.csv").status_code == 404
    assert c.get("/api/labeled/quasar/lightcurves.csv").status_code == 404


def test_class_light_curves_come_from_the_cache_one_row_per_point():
    _label("cl_lc_agn", "agn")
    point = lambda mjd, band: {"survey": "lsst", "kind": "detection", "mjd": mjd, "band": band, "alert_id": f"lsst:{mjd}",
                               "ra": 1.0, "dec": 2.0, "diff_flux": 1000.0, "diff_flux_err": 50.0, "mag": 20.1, "mag_err": 0.1}
    db.cache_put("cl_lc_agn", "antares", {"locus_id": "ANT_cl", "ra": 1.0, "dec": 2.0, "survey": {}, "tags": [],
                                          "catalogs": [], "catalog_matches": [], "lsst_details": {},
                                          "points": [point(60001.5, "r"), point(60000.5, "g")]})
    _label("cl_lc_uncached", "agn")
    r = TestClient(app).get("/api/labeled/agn/lightcurves.csv")
    assert r.status_code == 200 and f'filename="agn_lightcurves_{date.today():%Y%m%d}.csv"' in r.headers["content-disposition"]
    rows = [x for x in csv.DictReader(io.StringIO(r.text)) if x["object_id"].startswith("cl_lc")]
    assert [(x["object_id"], x["band"]) for x in rows] == [("cl_lc_agn", "g"), ("cl_lc_agn", "r")]
