"""A TNS match cached as none before the object was reported to TNS is stale once ANTARES lists a match: the vetter
fetches it again, and the watchlist counts it as matched, as the vetter's banner does."""

from dozynki import assemble, db, tns

LISTED = {"locus_id": "L1", "catalogs": [tns.CATALOG], "points": []}
MATCH = [{"name": "SN 2026abc", "type": "SN Ia", "sep": 0.3}]


def test_cached_none_is_fetched_again_once_antares_lists_a_match(monkeypatch):
    db.cache_put("st-1", "tns", [])
    monkeypatch.setattr(assemble.antares, "tns_matches", lambda locus: MATCH)
    assert assemble.tns_matches("st-1", LISTED) == MATCH
    assert db.cache_get("st-1", "tns")["data"] == MATCH


def test_cached_none_stays_when_antares_lists_nothing(monkeypatch):
    db.cache_put("st-2", "tns", [])
    monkeypatch.setattr(assemble.antares, "tns_matches", lambda locus: (_ for _ in ()).throw(AssertionError("fetched")))
    assert assemble.tns_matches("st-2", {"locus_id": "L2", "catalogs": [], "points": []}) == []


def test_watchlist_status_agrees_with_the_vetter():
    db.cache_put("st-3", "tns", [])
    db.cache_put("st-3", "antares", LISTED)
    assert tns.status_of("st-3")["tns"] == "matched"
    db.cache_put("st-4", "tns", [])
    db.cache_put("st-4", "antares", {"locus_id": "L4", "catalogs": [], "points": []})
    assert tns.status_of("st-4")["tns"] == "none"
