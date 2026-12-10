"""The Euclid DR1 lookup with ESA's query service and Lasair's lens list stubbed: coverage gates the source search,
details are joined by object_id, failures are reported and back off, and lenses match within their own radius."""

import io
import zipfile

import numpy as np
import pandas as pd
import pytest
from astropy.io import fits

from dozynki import euclid

RA, DEC = 80.3201956, -51.0687102
OID = -803201955510687102


@pytest.fixture
def tap(monkeypatch, tmp_path):
    """_tap answering from a table of (substring of the query -> DataFrame); records every query asked."""
    monkeypatch.setattr(euclid, "_down_until", 0.0)
    monkeypatch.setattr(euclid, "_lenses", None)
    lens_file = tmp_path / "lenses.csv"
    lens_file.write_text(f"{RA + 0.0002},{DEC},EUCL-DR1-L000001,2.0\n10.0,10.0,EUCL-DR1-L000002,5.0\n")
    monkeypatch.setattr(euclid, "LENSES_FILE", lens_file)  # fresh, so never downloaded
    asked, answers = [], {}

    def fake(adql):
        asked.append(adql)
        for key, df in answers.items():
            if key in adql:
                if isinstance(df, Exception):
                    raise df
                return df.copy()
        return pd.DataFrame()
    monkeypatch.setattr(euclid, "_tap", fake)
    return answers, asked


def _cone_row(oid, ra, dec, **kw):
    return {"object_id": oid, "right_ascension": ra, "declination": dec, "flux_detection_total": 1250.4,
            "flux_vis_psf": 400.0, "flux_h_templfit": 219.9, "point_like_prob": None, "spurious_flag": 0,
            "det_quality_flag": 2, "semimajor_axis": 20.0, **kw}


def test_uncovered_position_asks_only_for_coverage(tap):
    answers, asked = tap
    out = euclid.lookup(RA, DEC)
    assert out["covered"] is False and out["sources"] == [] and out["error"] is None
    assert len(asked) == 1 and "mosaic_product" in asked[0]


def test_covered_position_joins_details_by_object_id(tap):
    answers, asked = tap
    answers["mosaic_product"] = pd.DataFrame([{"tile_index": 102018694, "file_path": "/data/MER/VIS", "file_name": "m.fits"}])
    answers["mer_catalogue_wide_survey"] = pd.DataFrame([
        _cone_row(OID, RA, DEC), _cone_row(OID + 1, RA, DEC + 2 / 3600, spurious_flag=1)])  # spurious: dropped
    answers["phz_photo_z_wide"] = pd.DataFrame([{"object_id": OID, "phz_median": 0.06, "phz_70_int": "(0.03, 0.08)"}])
    answers["phz_classification_wide"] = pd.DataFrame([{"object_id": OID, "phz_classification": 2}])
    answers["spectro_z_spe_galaxy_candidates_wide_survey"] = pd.DataFrame([{"object_id": OID, "spe_z": 1.3766, "spe_z_err": 0.0002, "spe_z_prob": 1.0}])
    answers["spectra_source_wide"] = pd.DataFrame([{"object_id": OID, "file_name": "EUC_SIR.fits"}])
    out = euclid.lookup(RA, DEC)
    assert out["covered"] and out["tiles"] == [{"tile": 102018694, "file_path": "/data/MER/VIS/m.fits"}]
    [s] = out["sources"]
    assert s["object_id"] == str(OID) and s["survey"] == "wide" and s["sep"] == 0.0
    assert s["phz_class"] == "galaxy" and s["z_phot"] == 0.06 and s["z_phot_70"] == [0.03, 0.08]
    assert s["z_spec"] == 1.3766 and s["has_spectrum"] is True
    assert s["mag_vis"] == pytest.approx(23.9 - 2.5 * np.log10(1250.4), abs=1e-3) and s["semimajor_arcsec"] == 2.0
    [lens] = out["lenses"]
    assert lens["name"] == "EUCL-DR1-L000001" and lens["sep"] == pytest.approx(0.45, abs=0.01)
    assert lens["d_east"] == pytest.approx(0.45, abs=0.01) and lens["d_north"] == 0.0
    assert not any("JOIN" in q.upper() for q in asked)  # ESA times out on the joined query


def test_failure_is_reported_and_the_archive_is_left_alone_for_a_while(tap):
    answers, asked = tap
    answers["mosaic_product"] = RuntimeError("Job timeout/aborted.")
    out = euclid.lookup(RA, DEC)
    assert "timeout" in out["error"] and out["covered"] is None
    assert out["lenses"]  # the local lens list still answers
    n = len(asked)
    again = euclid.lookup(RA, DEC)
    assert "skipped" in again["error"] and len(asked) == n


def test_lens_outside_its_own_radius_is_not_a_match(tap):
    assert euclid.lenses(RA + 0.002, DEC) == []  # ~4.5" away, radius 2"


def test_spectrum_keeps_unmasked_pixels(monkeypatch):
    cols = [fits.Column(name="WAVELENGTH", format="E", array=np.array([12000.0, 12013.4, 12026.8])),
            fits.Column(name="SIGNAL", format="E", array=np.array([1.0, 2.0, 3.0])),
            fits.Column(name="MASK", format="J", array=np.array([0, 1, 0])),
            fits.Column(name="QUALITY", format="E", array=np.zeros(3)),
            fits.Column(name="VAR", format="E", array=np.array([0.04, 0.04, 0.0])),
            fits.Column(name="NDITH", format="I", array=np.ones(3))]
    f = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), fits.BinTableHDU.from_columns(cols)]).writeto(f)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(f"SPECTRA_RGS-dr1 {OID}.fits", f.getvalue())

    class R:
        content = z.getvalue()
        def raise_for_status(self): pass
    monkeypatch.setattr(euclid.requests, "get", lambda *a, **k: R())
    sp = euclid.spectrum(str(OID))
    assert sp["wavelength"] == [12000.0] and sp["flux"] == [1.0] and sp["err"] == [0.2]


def test_a_source_in_the_deep_and_wide_catalogs_is_shown_once_with_the_spectrum_it_has(tap):
    answers, _ = tap
    answers["mosaic_product"] = pd.DataFrame([{"tile_index": 1, "file_path": "/a", "file_name": "m1.fits"},
                                              {"tile_index": 1, "file_path": "/a", "file_name": "m2.fits"}])
    answers["mer_catalogue_deep_survey"] = pd.DataFrame([_cone_row(11, RA, DEC)])
    answers["mer_catalogue_wide_survey"] = pd.DataFrame([_cone_row(22, RA + 0.1 / 3600, DEC), _cone_row(33, RA, DEC + 3 / 3600)])
    answers["spectra_source_wide"] = pd.DataFrame([{"object_id": 22, "file_name": "s.fits"}])
    answers["spectro_z_spe_galaxy_candidates_wide_survey"] = pd.DataFrame([{"object_id": 22, "spe_z": 1.2, "spe_z_err": 0.001, "spe_z_prob": 0.99}])
    out = euclid.lookup(RA, DEC)
    assert out["tiles"] == [{"tile": 1, "file_path": "/a/m1.fits"}]
    assert [(s["object_id"], s["survey"], s.get("also_in"), s["spectrum_id"], s["z_spec"]) for s in out["sources"]] == [
        ("11", "deep", ["wide"], "22", 1.2), ("33", "wide", None, None, None)]
