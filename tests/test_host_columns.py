"""The label's host as export columns (export.host_columns): hosts from any catalog, with their matches."""
import json

from dozynki.export import HOST_COLUMNS, host_columns


def test_no_host_and_hostless():
    assert host_columns(None) == dict.fromkeys(HOST_COLUMNS)
    out = host_columns(json.dumps({"hostless": True}))
    assert out["host_hostless"] is True and out["host_catalog"] is None


def test_host_saved_before_matches_reads_as_legacy_survey():
    out = host_columns(json.dumps({"catalog": "ls_dr10", "ls_id": "10997405536237016", "sep": 4.6,
                                   "z_phot_median": 0.79, "z_spec": None}))
    assert out["host_catalog"] == "ls_dr10" and out["host_id"] == "10997405536237016"
    assert out["host_name"] == "LS 10997405536237016"
    assert out["host_z"] == 0.79 and out["host_z_kind"] == "photo-z"
    assert json.loads(out["host_matches"]) == []


def test_ned_host_with_matches():
    host = {"catalog": "ned", "id": "NGC 1365", "name": "NGC 1365", "sep": 12.0, "z_spec": 0.00546, "z_phot": None,
            "matches": [{"catalog": "ls_dr10", "id": "123", "name": "LS 123", "sep_host": 0.8, "auto": True, "z_phot": 0.01},
                        {"catalog": "euclid_dr1", "id": "-5", "name": "Euclid -5", "sep_host": 0.4, "auto": False}]}
    out = host_columns(json.dumps(host))
    assert out["host_catalog"] == "ned" and out["host_z"] == 0.00546 and out["host_z_kind"] == "spec"
    assert out["host_match_ls_dr10"] == "123" and out["host_match_euclid_dr1"] == "-5"
    assert out["host_match_simbad"] is None
    assert [m["auto"] for m in json.loads(out["host_matches"])] == [True, False]
