"""What a labeled object keeps (assemble.slim): host candidates are stored once, as Legacy Survey ids; after a
label the Legacy Survey list goes (the best host stays for the rules, the chosen host is in the label) and the
archival search keeps only its numbers per band. The rules see the same values either way.

Run with: .venv/bin/python -m pytest tests
"""

import random

from dozynki import archival, assemble, crossmatch, db, rejection

_n = iter(range(10**9))


def _galaxy(i, sep, d_dlr):
    return {"ls_id": 1000 + i, "ra": 150.0, "dec": 2.0, "type": "DEV", "mag_g": 21.0, "mag_r": 20.5 + i, "mag_z": 20.0,
            "shape_r": 1.5, "shape_e1": 0.1, "shape_e2": 0.0, "z_phot_median": 0.3, "z_phot_l68": 0.25,
            "z_phot_u68": 0.35, "z_spec": None, "sep": sep, "d_east": sep, "d_north": 0.0, "a": 1.5, "b": 1.2,
            "pa_deg": 10.0, "dlr": 1.4, "d_dlr": d_dlr}


def _xmatch():
    rows = [_galaxy(0, 4.0, 3.0), _galaxy(1, 0.3, 0.2), {"ls_id": 1002, "type": "PSF", "sep": 6.0, "mag_r": 18.0}]
    return crossmatch._with_hosts({"ra": 150.0, "dec": 2.0, "radius_arcsec": 10.0, "errors": {}, "context": {},
                                   "legacy_survey": rows, "gaia": [], "simbad": []})


def _archival():
    rng = random.Random(1)
    pts = [{"survey": "ps1", "mjd": 55000.0 + i, "band": "gri"[i % 3], "mag": 20.0 + rng.gauss(0, 0.05), "mag_err": 0.03}
           for i in range(12)]
    pts += [{"survey": "ztf_dr", "mjd": 58500.0 + i, "band": "r", "mag": 19.0 + 0.05 * i, "mag_err": None if i == 3 else 0.02}
            for i in range(25)]
    return {"points": pts, "errors": {}}


def _object():
    oid = f"7{next(_n):08d}"
    db.add_to_queue(oid, f"ANT_{oid}", 150.0, 2.0, "test", {})
    points = [{"survey": "lsst", "kind": "detection", "mjd": 60000.0 + i, "band": "r", "alert_id": f"lsst:{oid}{i}",
               "ra": 150.0, "dec": 2.0, "diff_flux": 1000.0, "diff_flux_err": 50.0, "mag": 21.0, "mag_err": 0.1,
               "sci_mag": 18.5 - 0.1 * i} for i in range(4)]
    db.cache_put(oid, "antares", {"locus_id": f"ANT_{oid}", "ra": 150.0, "dec": 2.0, "survey": {}, "tags": [],
                                  "catalogs": [], "catalog_matches": [], "points": points, "lsst_details": {}})
    db.cache_put(oid, "xmatch", _xmatch())
    db.cache_put(oid, "archival", _archival())
    return oid


def _label(oid):
    db.add_label({"object_id": oid, "phase": "blind", "klass": "agn", "created_at": db.now()})


def test_host_candidates_are_stored_as_ids_and_read_back_whole():
    stored = _xmatch()
    assert "host_candidates" not in stored and stored["host_ids"] == [1001, 1000]
    hosts = crossmatch.expand(stored)["host_candidates"]
    assert [h["ls_id"] for h in hosts] == [1001, 1000] and hosts[0]["z_phot_median"] == 0.3
    oid = _object()
    assert db.cache_get(oid, "xmatch")["data"]["host_candidates"] == hosts


def test_old_crossmatches_compact_to_ids():
    old = crossmatch.expand(_xmatch())  # as cached before host_ids: full copies in host_candidates
    small = crossmatch.compact(old)
    assert small["host_ids"] == [1001, 1000] and "host_candidates" not in small
    assert crossmatch.expand(small) == old


def test_slim_keeps_the_best_host_and_archival_numbers():
    oid = _object()
    _label(oid)
    before = {k: db.cache_get(oid, k)["fetched_at"] for k in ("xmatch", "archival")}
    assemble.slim(oid, search_archival=False)
    xm = db.cache_get(oid, "xmatch")
    assert xm["data"]["legacy_survey"] is None and xm["data"]["ls_trimmed"]
    assert [h["ls_id"] for h in xm["data"]["host_candidates"]] == [1001]
    assert set(xm["data"]["host_candidates"][0]) == set(crossmatch.TOP_HOST_FIELDS)
    arch = db.cache_get(oid, "archival")
    assert "points" not in arch["data"] and arch["data"]["summary"]["ps1"]["g"]["n"] == 4
    assert {k: db.cache_get(oid, k)["fetched_at"] for k in ("xmatch", "archival")} == before


def test_rules_see_the_same_values_after_slim():
    oid = _object()
    full = rejection.features(oid)
    _label(oid)
    assemble.slim(oid, search_archival=False)
    rejection._features_memo.clear()
    slim = rejection.features(oid)
    for key in ("ps1_n", "ps1_brightening", "ps1_median_mag_r", "ztf_dr_excess_rms", "host_d_dlr", "ls_hosts_fetched",
                "ls_host_sep", "host_z_phot", "host_mag_r", "host_size_arcsec"):
        assert slim[key] == full[key], key
    assert full["ps1_n"] == 12 and full["ztf_dr_excess_rms"] > 0.2 and full["ls_host_sep"] == 0.3
    assert slim == full


def test_reopening_a_labeled_object_looks_legacy_survey_up_again(monkeypatch):
    oid = _object()
    _label(oid)
    assemble.slim(oid, search_archival=False)
    monkeypatch.setattr(crossmatch, "legacy_survey", lambda ra, dec, radius: _xmatch()["legacy_survey"])
    assemble._xmatch(oid, db.cache_get(oid, "antares")["data"], frozenset(), False)
    xm = db.cache_get(oid, "xmatch")["data"]
    assert not xm.get("ls_trimmed") and len(xm["legacy_survey"]) == 3 and xm["host_candidates"][0]["ls_id"] == 1001


def test_archival_for_a_labeled_object_is_shown_but_only_summarized(monkeypatch):
    oid = _object()
    db.execute("DELETE FROM cache WHERE object_id = ? AND kind = 'archival'", (oid,))
    _label(oid)
    monkeypatch.setattr(archival, "run", lambda ra, dec: _archival())
    shown = assemble.load_archival(oid)
    assert len(shown["points"]) == 37
    assert db.cache_get(oid, "archival")["data"] == archival.summarize(_archival())


def test_slimming_old_labeled_objects_and_compacting_hosts():
    oid = _object()
    _label(oid)
    db.execute("UPDATE cache SET fetched_at = '2000-01-01T00:00:00+00:00' WHERE object_id = ?", (oid,))
    assert assemble.slim_labeled(4) >= 1
    assert db.cache_get(oid, "xmatch")["data"]["ls_trimmed"]
    other = _object()
    db.cache_rewrite(other, "xmatch", crossmatch.expand(_xmatch()))  # the old way
    assert assemble.compact_hosts() >= 1
    assert "host_ids" in db.query("SELECT payload FROM cache WHERE object_id = ? AND kind = 'xmatch'", (other,))[0]["payload"]


def test_objects_labeled_after_their_fetch_are_slimmed_at_once():
    oid = _object()  # fetched now, labeled a moment later: slim_labeled needn't wait for it to age
    db.add_label({"object_id": oid, "phase": "blind", "klass": "star", "created_at": "2999-01-01T00:00:00+00:00"})
    assemble.slim_labeled(4)
    assert db.cache_get(oid, "xmatch")["data"]["ls_trimmed"]
    assert "summary" in db.cache_get(oid, "archival")["data"]
    reopened = _object()
    db.add_label({"object_id": reopened, "phase": "blind", "klass": "star", "created_at": "2000-01-01T00:00:00+00:00"})
    assemble.slim_labeled(4)  # fetched after its label (looked up again) and not old yet: kept for now
    assert not db.cache_get(reopened, "xmatch")["data"].get("ls_trimmed")
