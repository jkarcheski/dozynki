"""When ANTARES has no TNS match for an object (it seems to match only as alerts arrive), ALeRCE's TNS lookup at
the object's position is asked instead; a "no match" is asked again after a day; a failed lookup isn't cached."""

import pytest

from dozynki import assemble, db, tns
from dozynki.brokers import alerce

UNLISTED = {"locus_id": "L9", "catalogs": [], "points": [], "ra": 54.6678, "dec": -27.8353}
FOUND = [{"name": "AT 2026akfv", "type": None, "sep": 0.0, "source": "alerce"}]


def _no_antares(monkeypatch):
    monkeypatch.setattr(assemble.antares, "tns_matches", lambda locus: (_ for _ in ()).throw(AssertionError("asked ANTARES")))


def test_unlisted_object_is_looked_up_at_alerce(monkeypatch):
    _no_antares(monkeypatch)
    seen = []
    monkeypatch.setattr(alerce, "tns_matches", lambda ra, dec, oid=None: seen.append((ra, dec, oid)) or FOUND)
    assert assemble.tns_matches("al-1", UNLISTED) == FOUND
    assert seen == [(54.6678, -27.8353, "al-1")]
    assert db.cache_get("al-1", "tns")["data"] == FOUND
    assert tns.status_of("al-1")["tns_name"] == "AT 2026akfv"


def test_alerce_failure_is_not_cached(monkeypatch):
    _no_antares(monkeypatch)
    monkeypatch.setattr(alerce, "tns_matches", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    assert assemble.tns_matches("al-2", UNLISTED) == []
    assert db.cache_get("al-2", "tns") is None


def test_cached_none_is_asked_again_after_a_day(monkeypatch):
    _no_antares(monkeypatch)
    db.execute("INSERT OR REPLACE INTO cache (object_id, kind, fetched_at, payload) VALUES ('al-3', 'tns', '2020-01-01T00:00:00+00:00', '[]')")
    monkeypatch.setattr(alerce, "tns_matches", lambda *a: FOUND)
    assert assemble.tns_matches("al-3", UNLISTED) == FOUND


def test_antares_match_wins_over_alerce(monkeypatch):
    monkeypatch.setattr(tns.antares, "tns_matches", lambda locus: [{"name": "SN 2026abc", "type": "SN Ia", "sep": 0.3}])
    monkeypatch.setattr(alerce, "tns_matches", lambda *a: (_ for _ in ()).throw(AssertionError("asked ALeRCE")))
    assert tns.fetch_matches("al-4", "L4", 1.0, 2.0)[0]["name"] == "SN 2026abc"


class _Resp:
    def __init__(self, body): self.body = body
    def raise_for_status(self): pass
    def json(self): return self.body


@pytest.mark.parametrize("dra, internal, kept", [(0.0, "", True), (10 / 3600, "", False), (10 / 3600, "LSST-AP-DO-123", True)])
def test_alerce_match_must_be_close_or_name_the_object(monkeypatch, dra, internal, kept):
    monkeypatch.undo()  # the real alerce.tns_matches, with requests stubbed
    body = {"object_data": {"objname": "2026akfv", "name_prefix": "AT", "radeg": 10.0 + dra, "decdeg": 0.0,
                            "object_type": {"id": None, "name": None}, "discoverydate": "2026-11-14 06:33:57",
                            "reporting_group": {"group_name": "Lasair"}, "discoverer_internal_name": internal}}
    monkeypatch.setattr(alerce.requests, "post", lambda *a, **k: _Resp(body))
    out = alerce.tns_matches(10.0, 0.0, "123")
    assert bool(out) == kept
    if kept:
        assert out[0]["name"] == "AT 2026akfv" and out[0]["reporting_group"] == "Lasair" and out[0]["source"] == "alerce"


def test_alerce_no_match(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(alerce.requests, "post", lambda *a, **k: _Resp({"data": [], "id_code": 200}))
    assert alerce.tns_matches(10.0, 0.0) == []
