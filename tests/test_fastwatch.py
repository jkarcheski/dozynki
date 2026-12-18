"""fastwatch: young fast risers are posted to Slack once each, only for labelers who turned the watch on.

Run with: .venv/bin/python -m pytest tests
"""

from datetime import datetime, timezone

import pytest

from dozynki import daily, db, fastwatch, lists, slack
from dozynki.brokers import antares

NOW = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)  # 03:00 at Cerro Pachón: dark
NOW_MJD = fastwatch._mjd(NOW)


def _det(mjd, mag, band="r", **kw):
    return {"kind": "detection", "survey": "lsst", "band": band, "mjd": mjd, "mag": mag, "mag_err": 0.05,
            "diff_flux": 10 ** ((31.4 - mag) / 2.5), "alert_id": f"lsst:{mjd}", **kw}


def _lc(points, locus="ANT2026x"):
    return {"locus_id": locus, "points": points}


def test_sun_altitude_day_and_night():
    assert fastwatch.observing(NOW)
    assert not fastwatch.observing(datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc))  # 15:00 local


def test_fast_and_young():
    cfg = {"fast_min_rate": 0.5, "fast_young_days": 2.0}
    rising = fastwatch.measure(_lc([_det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.0)]))
    assert rising["rise_rate"] == pytest.approx(1 / 0.9)
    assert fastwatch.is_fast(rising, cfg, NOW_MJD)
    slow = fastwatch.measure(_lc([_det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.9)]))
    assert not fastwatch.is_fast(slow, cfg, NOW_MJD)
    old = fastwatch.measure(_lc([_det(NOW_MJD - 5.0, 23.0), _det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.0)]))
    assert not fastwatch.is_fast(old, cfg, NOW_MJD)
    rock = fastwatch.measure(_lc([_det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.0, ss_object_id=99)]))
    assert not fastwatch.is_fast(rock, cfg, NOW_MJD)


def test_check_posts_once_with_cutout(monkeypatch):
    daily.save_settings("fw_on", {"fast": True})
    daily.save_settings("fw_off", {"fast": False})
    monkeypatch.setattr(slack, "webhook_for", lambda labeler: "https://hooks.slack.com/x")
    monkeypatch.setattr(daily, "posts", lambda labeler: True)
    loci = [{"locus_id": "L1", "dia_object_id": 111, "first_mjd": NOW_MJD - 1.0, "last_mjd": NOW_MJD - 0.1, "ss_ids": []},
            {"locus_id": "L2", "dia_object_id": 222, "first_mjd": NOW_MJD - 1.0, "last_mjd": NOW_MJD - 0.1, "ss_ids": []}]
    monkeypatch.setattr(fastwatch.nightrun, "_slices", lambda filters: [(0, 360, 2)])
    monkeypatch.setattr(fastwatch.nightrun, "_list", lambda filters, slices: loci)
    curves = {"L1": _lc([_det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.0)], "L1"),
              "L2": _lc([_det(NOW_MJD - 1.0, 22.0), _det(NOW_MJD - 0.1, 21.95)], "L2")}
    monkeypatch.setattr(antares, "get_locus", lambda locus_id: curves[locus_id])
    monkeypatch.setattr(antares, "thumbnails", lambda alert_id: {"difference": "https://storage.googleapis.com/d.png"})
    sent = []
    monkeypatch.setattr(slack, "post", lambda webhook, text, blocks=None: sent.append((text, blocks)))
    listed = []
    monkeypatch.setattr(lists, "load", lambda name, text, **kw: listed.append((name, text)))
    fastwatch._measured.clear()

    assert fastwatch.check(NOW) == {"fw_on": ["111"]}
    text, blocks = sent[0]
    assert "111" in text and "222" not in text
    assert blocks[1]["accessory"]["image_url"] == "https://storage.googleapis.com/d.png"
    assert listed == [(fastwatch.list_name("fw_on"), "111")]

    assert fastwatch.check(NOW) == {}  # posted once
    assert len(sent) == 1
    assert db.query("SELECT object_id FROM fast_alerts WHERE labeler = 'fw_on'")[0]["object_id"] == "111"
