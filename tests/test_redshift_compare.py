"""The compare page's SELDON-redshift panel (compare.redshifts): which measured redshift each fitted object is set
against, and the scores, on made-up objects with known answers.

Run with: .venv/bin/python -m pytest tests
"""

import pytest

from dozynki import compare, db


def _object(oid, z, lo, hi, n_points=20, tns_z=None, host=None, version="vZ"):
    db.add_to_queue(oid, f"ANT_{oid}", 150.0, 2.0, "test", {})
    db.cache_put(oid, f"seldon@{version}:tester", {"enabled": True, "version": version, "fits": {"all": {"result": {
        "classes": {"SNIa": 1.0}, "redshift": {"z": z, "lo": lo, "hi": hi}, "n_given": n_points}}}})
    if tns_z is not None:
        db.cache_put(oid, "tns", [{"name": f"SN {oid[-3:]}", "type": "SN Ia", "redshift": tns_z, "sep": 0.2}])
    if host is not None:
        db.cache_put(oid, "xmatch", {"errors": {}, "host_candidates": [host]})


def test_spec_z_prefers_tns_then_the_host_and_photo_z_is_its_own_reference():
    _object("1900000000000000001", 0.30, 0.25, 0.35, tns_z=0.10, host={"ls_id": 1, "d_dlr": 1.0, "z_spec": 0.11, "z_phot_median": 0.2})
    _object("1900000000000000002", 0.21, 0.15, 0.25, host={"ls_id": 2, "d_dlr": 1.0, "z_spec": 0.20, "z_phot_median": 0.3})
    _object("1900000000000000003", 0.50, 0.40, 0.60, host={"ls_id": 3, "d_dlr": 6.0, "z_spec": 0.50})  # too far: no host
    _object("1900000000000000004", 0.40, 0.30, 0.50, n_points=150)  # nothing measured
    out = compare.redshifts("vZ", reference="spec", all_sources=True)
    got = {o["object_id"][-1]: o for o in out["objects"]}
    assert set(got) == {"1", "2"} and out["n_fitted"] >= 4
    assert (got["1"]["ref"], got["1"]["ref_source"]) == (0.10, "tns") and got["1"]["dz"] == pytest.approx(0.2 / 1.1)
    assert (got["2"]["ref"], got["2"]["ref_source"]) == (0.20, "host_spec")
    s = out["stats"]
    assert s["n"] == 2 and s["outliers"]["k"] == 1 and s["in68"]["k"] == 1  # 0.20 inside [0.15, 0.25]; 0.10 not in [0.25, 0.35]
    assert s["nmad"] == pytest.approx(1.4826 * abs(0.2 / 1.1 - 0.01 / 1.2) / 2)
    phot = compare.redshifts("vZ", reference="host_phot", all_sources=True)
    assert {o["object_id"][-1]: o["ref"] for o in phot["objects"]} == {"1": 0.2, "2": 0.3}
    assert [b["n"] for b in phot["by_points"]] == [0, 2, 0, 0]


def test_an_unknown_reference_is_refused():
    with pytest.raises(ValueError):
        compare.redshifts("vZ", reference="guess")


def test_fits_can_be_kept_by_grade_and_are_scored_by_grade():
    from dozynki import db
    for i, (med, z) in enumerate(((1.0, 0.11), (8.0, 0.9))):
        oid = f"190000000000000010{i}"
        _object(oid, z, z - 0.05, z + 0.05, tns_z=0.10, version="vG")
        hit = db.cache_get(oid, "seldon@vG:tester")["data"]
        hit["fits"]["all"]["quality"] = {"med_abs_r_det": med, "n_det": 5}
        db.cache_put(oid, "seldon@vG:tester", hit)
    out = compare.redshifts("vG", reference="tns", all_sources=True)
    assert {b["label"]: b["n"] for b in out["by_grade"]} == {"good": 1, "fair": 0, "poor": 1, "not graded": 0}
    assert [o["grade"] for o in out["objects"]] == ["poor", "good"]
    good = compare.redshifts("vG", reference="tns", all_sources=True, grade="good")
    assert [o["object_id"][-1] for o in good["objects"]] == ["0"] and good["stats"]["outliers"]["k"] == 0
    assert good["by_grade"][2]["n"] == 1  # the table still shows every grade
