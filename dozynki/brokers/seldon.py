"""SELDON on an object's LSST light curve: its class probabilities and its fitted, forecast light curve.

SELDON (Supernova Explosions Learned by Deep ODE Networks; SkAI Institute, arXiv:2603.04392) encodes a sparse,
irregular multiband light curve with a neural ODE and decodes it into a smooth curve in every band, which it
can run past the last point; an energy model on its latent space gives class probabilities. It was trained on
simulated (ELAsTiCC) supernova-like transients only, so it has no class for AGN, variable stars or bogus.

It runs locally through LINCC's hyrax_seldon in an environment of its own (config.SELDON_PYTHON), as a
long-lived worker process (seldon_worker.py) that loads the model once. When SELDON is served through SCIMMA,
only _Worker needs replacing: fetch() and what it returns stay the same.

SELDON fits difference fluxes (it was trained on ELAsTiCC's difference-image FLUXCAL), never total (sci) mags.
It is run on each source's light curve on its own and on all of them together, so the fits can be compared:
  lsst  ANTARES's LSST detections plus Babamul's LSST forced photometry
  ztf   ANTARES's ZTF detections plus Babamul's ZTF forced photometry
  yse   the labeler's YSE PZ photometry (ZTF, ATLAS, Pan-STARRS, DECam, LSST...), from its magnitudes
  all   the three together, YSE PZ points already given by ANTARES or Babamul left out
SELDON knows the LSST bands; other filters are added from their transmission curves (FILTERS, in FILTER_DIR;
see seldon_worker.py). A point in a filter it has no curve for is left out, and the fit says so.
"""

import json
import selectors
import subprocess
import threading
import time
from pathlib import Path

from .. import config
from . import yse

WORKER = Path(__file__).resolve().parent.parent / "seldon_worker.py"
FILTER_DIR = Path(__file__).resolve().parent.parent / "seldon_filters"
#: SELDON band name: its transmission curve in the SVO Filter Profile Service (fetch_filters)
FILTERS = {
    "ztf_g": "Palomar/ZTF.g", "ztf_r": "Palomar/ZTF.r", "ztf_i": "Palomar/ZTF.i",
    "atlas_c": "Misc/Atlas.cyan", "atlas_o": "Misc/Atlas.orange",
    **{f"ps1_{b}": f"PAN-STARRS/PS1.{b}" for b in "grizyw"},
    **{f"decam_{b.lower()}": f"CTIO/DECam.{b}" for b in "ugrizY"},
}
SOURCES = {"lsst": "LSST", "ztf": "ZTF", "yse": "YSE PZ", "all": "All together"}
YSE_MAX_MAG_ERR = 1  # as the vetter: larger errors are YSE PZ's non-detections
START_TIMEOUT = 300  # first start: importing torch and building the model
RUN_TIMEOUT = 60
RETRY_START_SECONDS = 600  # after the worker failed to start, try again only after this long
FORECAST_DAYS = 30
SAME_EPOCH_DAYS = 0.001  # a forced point this close to a detection in its band is the same epoch


def hparams_path(weights=None, explicit=None):
    """The run config to build SELDON from: SELDON_CONFIG, else hparams.yaml beside the weights, else in the
    run directory a Lightning checkpoint sits under (<run>/checkpoints/<name>.ckpt)."""
    explicit = config.SELDON_CONFIG if explicit is None else explicit
    if explicit:
        return Path(explicit)
    w = Path(weights or config.SELDON_WEIGHTS)
    for candidate in (w.parent / "hparams.yaml", w.parent.parent / "hparams.yaml"):
        if candidate.is_file():
            return candidate
    return None


def _band(survey, band):
    """SELDON's name for a survey's band: LSST's own letters, else <survey>_<band>."""
    return band if survey == "lsst" else f"{survey}_{band}"


def _same_epoch(p, taken):
    return any(abs(p["mjd"] - m) < SAME_EPOCH_DAYS for m in taken.get(p["band"], ()))


def _by_band(points):
    out = {}
    for p in points:
        out.setdefault(p["band"], []).append(p["mjd"])
    return out


def _sorted(points):
    return sorted(points, key=lambda p: (p["mjd"], p["band"]))


def light_curve(ant_points, forced_phot, survey="lsst"):
    """The points SELDON is given for one survey: its detections (detected) and its forced photometry not at a
    detection's epoch, each {mjd, band, flux, flux_err, detected} in nJy, oldest first."""
    dets = [{"mjd": p["mjd"], "band": _band(survey, p["band"]), "flux": p["diff_flux"], "flux_err": p["diff_flux_err"],
             "detected": True}
            for p in ant_points or []
            if p.get("survey") == survey and p.get("kind") == "detection"
            and p.get("diff_flux") is not None and p.get("diff_flux_err")]
    taken = _by_band(dets)
    forced = [q for q in ({"mjd": p["mjd"], "band": _band(survey, p["band"]), "flux": p["diff_flux"],
                           "flux_err": p["diff_flux_err"], "detected": False}
                          for p in forced_phot or []
                          if p.get("survey") == survey and p.get("diff_flux") is not None and p.get("diff_flux_err"))
              if not _same_epoch(q, taken)]
    return _sorted(dets + forced)


def yse_band(p):
    """SELDON's name for a YSE PZ point's filter, from its telescope, instrument and band; None if unknown."""
    telescope, instrument = (p.get("telescope") or "").lower(), (p.get("instrument") or "").lower()
    band = (p.get("band") or "").split("-")[0].lower()
    band = {"orange": "o", "cyan": "c"}.get(band, band)
    if not band or band == "unknown":
        return None
    if "ztf" in instrument or telescope == "p48":
        survey = "ztf"
    elif "atlas" in telescope or "atlas" in instrument:
        survey = "atlas"
    elif "pan-starrs" in telescope or "gpc" in instrument:
        survey = "ps1"
    elif "decam" in instrument:
        survey = "decam"
    elif "lsst" in instrument or "rubin" in telescope:
        survey = "lsst"
    else:
        return None
    return _band(survey, band)


def yse_light_curve(photometry, lsst_detections=()):
    """YSE PZ's own photometry as SELDON points (yse.with_fluxes): a source's forced fluxes, non-detections
    included, where its FLUXCAL is on the AB zero point; else its detections, flux from the magnitude. LSST
    detections ANTARES already has (filed under P48 in YSE PZ) are left out; repeats (YSE PZ lists some points
    under two band names) are kept once."""
    seen, points = set(), []
    for p in yse.with_fluxes(photometry or [], lsst_detections):
        band = yse_band(p)
        if band is None or p.get("mjd") is None or p.get("lsst_copy"):
            continue
        detected = p.get("mag") is not None and p.get("mag_err") is not None and 0 < p["mag_err"] <= YSE_MAX_MAG_ERR
        if p.get("diff_flux") is not None:
            flux, flux_err = p["diff_flux"], p["diff_flux_err"]
        elif detected:
            flux = 10 ** (-0.4 * (p["mag"] - 31.4))
            flux_err = flux * p["mag_err"] / 1.0857
        else:
            continue  # a magnitude limit without a flux: nothing SELDON can be given
        key = (round(p["mjd"], 3), band, round(flux, 3))
        if key in seen:
            continue
        seen.add(key)
        points.append({"mjd": p["mjd"], "band": band, "flux": flux, "flux_err": flux_err, "detected": detected})
    return _sorted(points)


def light_curves(ant_points, babamul=None, yse_photometry=None):
    """{source: points} for each of SOURCES."""
    babamul = babamul or {}
    curves = {"lsst": light_curve(ant_points, babamul.get("forced_phot"), "lsst"),
              "ztf": light_curve(ant_points, (babamul.get("ztf_match") or {}).get("forced_phot"), "ztf"),
              "yse": yse_light_curve(yse_photometry, [p for p in ant_points or []
                                                      if p.get("survey") == "lsst" and p.get("kind") == "detection"])}
    taken = _by_band(curves["lsst"] + curves["ztf"])
    curves["all"] = _sorted(curves["lsst"] + curves["ztf"] + [p for p in curves["yse"] if not _same_epoch(p, taken)])
    return curves


def signature(points):
    """What SELDON's result for these points depends on, to tell when the light curve has grown."""
    return {"n": len(points), "last_mjd": max((p["mjd"] for p in points), default=None)}


class _Worker:
    """seldon_worker.py, started on first use and kept running; one request at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.failed = None  # (time, error) of the last failed start

    def _readline(self, timeout):
        sel = selectors.DefaultSelector()
        sel.register(self.proc.stdout, selectors.EVENT_READ)
        try:
            if not sel.select(timeout):
                raise TimeoutError(f"SELDON gave no answer in {timeout} s")
        finally:
            sel.close()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("the SELDON worker stopped")
        return json.loads(line)

    def _stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
        self.proc = None

    def _start(self):
        if self.failed and time.monotonic() - self.failed[0] < RETRY_START_SECONDS:
            raise RuntimeError(self.failed[1])
        hparams = hparams_path()
        if hparams is None:
            raise RuntimeError(f"no hparams.yaml found for {config.SELDON_WEIGHTS}; set SELDON_CONFIG")
        try:
            self.proc = subprocess.Popen([config.SELDON_PYTHON, str(WORKER), config.SELDON_WEIGHTS, str(hparams),
                                          str(FILTER_DIR)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, bufsize=1)
            ready = self._readline(START_TIMEOUT)
            if not ready.get("ok"):
                raise RuntimeError(ready.get("error"))
        except Exception as e:
            self._stop()
            self.failed = (time.monotonic(), f"SELDON didn't start: {e}")
            raise RuntimeError(self.failed[1]) from None
        self.failed = None

    def run(self, request):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            try:
                self.proc.stdin.write(json.dumps(request) + "\n")
                self.proc.stdin.flush()
                reply = self._readline(RUN_TIMEOUT)
            except Exception:
                self._stop()  # a wedged or dead worker is replaced on the next request
                raise
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error"))
        return reply["result"]


_worker = _Worker()


def fit(points):
    """{"input": signature, "result": SELDON's output | None, "errors": {}} for one light curve. result has
    no_points (none in a band SELDON knows), else classes (probabilities by class), curves ({band: {mjd, flux}},
    nJy, running FORECAST_DAYS past the last point), peaks ({band: {mjd, flux, mag}}), chi2_per_point,
    n_points and skipped_bands ({band: points left out})."""
    out = {"input": signature(points), "result": None, "errors": {}}
    if not points:
        out["errors"]["points"] = "no photometry"
        return out
    try:
        out["result"] = _worker.run({"points": points, "forecast_days": FORECAST_DAYS})
    except Exception as e:
        out["errors"]["model"] = str(e)
    if out["result"] and out["result"].get("curves"):
        out["quality"] = fit_quality(points, out["result"])
    return out


def fetch_filters(folder=FILTER_DIR):
    """Download FILTERS' transmission curves (Angstrom, throughput) from the SVO Filter Profile Service."""
    import requests
    folder.mkdir(exist_ok=True)
    for band, svo_id in FILTERS.items():
        r = requests.get("https://svo2.cab.inta-csic.es/theory/fps/getdata.php", params={"format": "ascii", "id": svo_id},
                         timeout=60)
        r.raise_for_status()
        rows = [line for line in r.text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if len(rows) < 10:
            raise RuntimeError(f"SVO returned no curve for {svo_id}")
        (folder / f"{band}.dat").write_text(f"# {svo_id} from the SVO Filter Profile Service: Angstrom, throughput\n"
                                            + "\n".join(rows) + "\n")
        print(band, svo_id, len(rows), "rows")


if __name__ == "__main__":
    fetch_filters()


def fit_quality(points, result):
    """How well a fit's curve goes through the points it was given, from its own output: each point's residual in
    its own errors, r = (flux - curve) / flux_err, and whether it lies in the fit's 68% predictive band.

    {n, n_det, chi2_det (mean r^2 over detections), med_abs_r_det (median |r|, robust to a few bad points),
    within3_det (share of detections with |r| < 3), in_band_det (share inside the 68% band; about 68% if the band
    were right), within3 (all points, non-detections included)}. Detections carry the transient, so they decide;
    the many forced points around it are mostly near zero and easy to fit. None if nothing to measure."""
    import numpy as np
    curves = (result or {}).get("curves") or {}
    r, det, inband = [], [], []
    for p in points:
        c = curves.get(p["band"])
        if not c or not p.get("flux_err") or not c.get("mjd"):
            continue
        model = float(np.interp(p["mjd"], c["mjd"], c["flux"]))
        r.append((p["flux"] - model) / p["flux_err"])
        det.append(bool(p.get("detected")))
        if c.get("lo") and c.get("hi"):
            lo, hi = float(np.interp(p["mjd"], c["mjd"], c["lo"])), float(np.interp(p["mjd"], c["mjd"], c["hi"]))
            inband.append(lo <= p["flux"] <= hi)
        else:
            inband.append(None)
    if not r:
        return None
    r, det = np.array(r), np.array(det)
    rd = r[det]
    band_d = [b for b, d in zip(inband, det) if d and b is not None]
    rnd = lambda v: None if v is None else round(float(v), 3)
    return {"n": len(r), "n_det": int(det.sum()),
            "chi2_det": rnd(np.mean(rd ** 2)) if len(rd) else None,
            "med_abs_r_det": rnd(np.median(np.abs(rd))) if len(rd) else None,
            "within3_det": rnd(np.mean(np.abs(rd) < 3)) if len(rd) else None,
            "in_band_det": rnd(np.mean(band_d)) if band_d else None,
            "within3": rnd(np.mean(np.abs(r) < 3))}


# A fit's grade, from the median |residual| of the detections in their own errors (fit_quality's med_abs_r_det):
# robust to a few bad points, and the detections are what carries the transient. Over v1-epoch1086's all-together
# fits of the labeled transients about a quarter are good and half poor.
GOOD_MED_R = 2.0
POOR_MED_R = 5.0


def fit_grade(quality):
    """"good", "fair" or "poor" by the detections' median |residual|; None when there's nothing to grade."""
    m = (quality or {}).get("med_abs_r_det")
    if m is None:
        return None
    return "good" if m <= GOOD_MED_R else "fair" if m <= POOR_MED_R else "poor"
