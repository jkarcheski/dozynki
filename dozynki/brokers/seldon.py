"""SELDON on an object's LSST light curve: its class probabilities and its fitted, forecast light curve.

SELDON (Supernova Explosions Learned by Deep ODE Networks; SkAI Institute, arXiv:2603.04392) encodes a sparse,
irregular multiband light curve with a neural ODE and decodes it into a smooth curve in every band, which it
can run past the last point; an energy model on its latent space gives class probabilities. It was trained on
simulated (ELAsTiCC) supernova-like transients only, so it has no class for AGN, variable stars or bogus.

It runs locally through LINCC's hyrax_seldon in an environment of its own (config.SELDON_PYTHON), as a
long-lived worker process (seldon_worker.py) that loads the model once. When SELDON is served through SCIMMA,
only _Worker needs replacing: fetch() and what it returns stay the same.

Input is what the vetter shows: ANTARES's LSST detections plus Babamul's LSST forced photometry (difference
fluxes in nJy). ZTF points are left out: SELDON was trained on LSST passbands.
"""

import json
import selectors
import subprocess
import threading
import time
from pathlib import Path

from .. import config

WORKER = Path(__file__).resolve().parent.parent / "seldon_worker.py"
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


def light_curve(ant_points, forced_phot):
    """The points SELDON is given: LSST detections (detected) and LSST forced photometry not at a detection's
    epoch, each {mjd, band, flux, flux_err, detected} in nJy, oldest first."""
    dets = [{"mjd": p["mjd"], "band": p["band"], "flux": p["diff_flux"], "flux_err": p["diff_flux_err"], "detected": True}
            for p in ant_points or []
            if p.get("survey") == "lsst" and p.get("kind") == "detection"
            and p.get("diff_flux") is not None and p.get("diff_flux_err")]
    by_band = {}
    for d in dets:
        by_band.setdefault(d["band"], []).append(d["mjd"])
    forced = [{"mjd": p["mjd"], "band": p["band"], "flux": p["diff_flux"], "flux_err": p["diff_flux_err"], "detected": False}
              for p in forced_phot or []
              if p.get("survey") == "lsst" and p.get("diff_flux") is not None and p.get("diff_flux_err")
              and not any(abs(p["mjd"] - m) < SAME_EPOCH_DAYS for m in by_band.get(p["band"], ()))]
    return sorted(dets + forced, key=lambda p: (p["mjd"], p["band"]))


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
            self.proc = subprocess.Popen([config.SELDON_PYTHON, str(WORKER), config.SELDON_WEIGHTS, str(hparams)],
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


def fetch(dia_object_id, ant_points, forced_phot):
    """{"enabled", "input": signature, "result": SELDON's output | None, "errors": {}} for an LSST object;
    dia_object_id is None for objects sampled from ZTF. result has too_short (fewer points than the model's
    min_points), else classes (probabilities by class), curves ({band: {mjd, flux}}, nJy, running
    FORECAST_DAYS past the last point), peaks ({band: {mjd, flux, mag}}) and chi2_per_point."""
    if not config.SELDON_ENABLED:
        return {"enabled": False}
    points = light_curve(ant_points, forced_phot)
    result = {"enabled": True, "input": signature(points), "result": None, "errors": {}}
    if not dia_object_id:
        result["errors"]["lsst"] = "LSST objects only"
        return result
    if not points:
        result["errors"]["lsst"] = "no LSST photometry"
        return result
    try:
        result["result"] = _worker.run({"points": points, "forecast_days": FORECAST_DAYS})
    except Exception as e:
        result["errors"]["model"] = str(e)
    return result
