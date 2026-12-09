"""A SALT3 fit (sncosmo) of an object's light curve: the SN Ia template's stretch x1, color c, peak time t0 and
amplitude x0, and the redshift when TNS has none. A fit says how Ia-like a light curve is, in parameters people
know; a bad chi-squared or parameters at their bounds mean it isn't one.

It is given the same points as SELDON's "all together" fit (brokers/seldon.light_curves: LSST and ZTF difference
fluxes, forced photometry included, and YSE PZ's other surveys), in filters sncosmo has (BANDS); others are left
out and counted. sncosmo fits in-process, in a fraction of a second; its model and filter curves are downloaded
once into DATA_DIR/sncosmo.

Only the points between PHASE_RANGE rest-frame days of peak count (sncosmo's phase_range: a first fit finds t0,
the second keeps only those), so years of forced photometry around the transient don't drag it.
"""

import math
import time
import warnings

from .. import config
from . import seldon

MODEL = "salt3"
#: SELDON's band name -> sncosmo's
BANDS = {
    **{b: f"lsst{b}" for b in "ugrizy"},
    **{f"ztf_{b}": f"ztf{b}" for b in "gri"},
    "atlas_c": "atlasc", "atlas_o": "atlaso",
    **{f"ps1_{b}": f"ps1::{b}" for b in "grizy"},
    **{f"decam_{b}": f"des{b}" for b in "grizy"},
}
ZP = 31.4  # nJy, AB
PHASE_RANGE = (-20, 50)  # rest-frame days from peak
Z_BOUNDS = (0.01, 0.8)
BOUNDS = {"x1": (-5, 5), "c": (-0.5, 1.0)}
T0_WINDOW = 40  # days either side of the brightest point (by S/N) t0 may go
GRID_POINTS = 120
MIN_POINTS = 5


def _sncosmo():
    import sncosmo  # imported on first fit: astropy and iminuit take a second or two
    path = config.DATA_DIR / "sncosmo"
    path.mkdir(parents=True, exist_ok=True)
    sncosmo.conf.data_dir = str(path)
    return sncosmo


def signature(points):
    return seldon.signature(points)


def _at_bound(name, value, bounds):
    lo, hi = bounds
    return abs(value - lo) < 1e-3 * (hi - lo) or abs(value - hi) < 1e-3 * (hi - lo)


def fit(points, redshift=None):
    """{"input": signature, "result": ... | None, "errors": {}} for one light curve. result has the fitted
    params ({z, t0, x0, x1, c}) and their errors, z_fixed (TNS's redshift was used), chi2, ndof, n_points
    (fitted, within PHASE_RANGE), n_given, skipped_bands, at_bounds (params that ended on a bound: a poor fit),
    peak_mag (rest-frame Bessell B, AB), curves ({band: {mjd, flux}} in nJy, SELDON's band names) and seconds."""
    out = {"input": signature(points), "result": None, "errors": {}}
    usable = [p for p in points if p["band"] in BANDS]
    skipped = {}
    for p in points:
        if p["band"] not in BANDS:
            skipped[p["band"]] = skipped.get(p["band"], 0) + 1
    if len(usable) < MIN_POINTS:
        out["errors"]["points"] = f"{len(usable)} points in filters SALT has (needs {MIN_POINTS})"
        return out
    started = time.perf_counter()
    try:
        import numpy as np
        from astropy.table import Table
        sncosmo = _sncosmo()
        data = Table({"time": [p["mjd"] for p in usable], "band": [BANDS[p["band"]] for p in usable],
                      "flux": [p["flux"] for p in usable], "fluxerr": [p["flux_err"] for p in usable],
                      "zp": [ZP] * len(usable), "zpsys": ["ab"] * len(usable)})
        model = sncosmo.Model(source=MODEL)
        snr = np.asarray(data["flux"]) / np.asarray(data["fluxerr"])
        t_peak = float(data["time"][int(np.argmax(snr))])
        bounds = dict(BOUNDS, t0=(t_peak - T0_WINDOW, t_peak + T0_WINDOW))
        names = ["t0", "x0", "x1", "c"]
        if redshift:
            model.set(z=float(redshift))
        else:
            names, bounds["z"] = ["z", *names], Z_BOUNDS
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res, fitted = sncosmo.fit_lc(data, model, names, bounds=bounds, phase_range=PHASE_RANGE, modelcov=True)
        params = dict(zip(res.param_names, (float(v) for v in res.parameters)))
        z = params["z"]
        grid = np.linspace(params["t0"] + PHASE_RANGE[0] * (1 + z), params["t0"] + PHASE_RANGE[1] * (1 + z), GRID_POINTS)
        curves = {}
        for band in sorted({p["band"] for p in usable}):
            try:
                flux = fitted.bandflux(BANDS[band], grid, zp=ZP, zpsys="ab")
            except ValueError:  # the band is outside the model's wavelengths at this redshift
                continue
            curves[band] = {"mjd": grid.round(3).tolist(), "flux": [round(float(f), 3) for f in flux]}
        try:
            peak_mag = float(fitted.source_peakmag("bessellb", "ab"))
        except Exception:  # noqa: BLE001 - a peak we can't compute isn't a failed fit
            peak_mag = None
        out["result"] = {
            "model": MODEL,
            "params": {k: round(v, 6 if k == "x0" else 4) for k, v in params.items()},
            "errors": {k: round(float(v), 6 if k == "x0" else 4) for k, v in res.errors.items()},
            "z_fixed": bool(redshift),
            "chi2": round(float(res.chisq), 2), "ndof": int(res.ndof),
            "n_points": int(res.ndof + len(res.vparam_names)), "n_given": len(usable),
            "skipped_bands": skipped,
            "at_bounds": [k for k, b in bounds.items() if k in params and _at_bound(k, params[k], b)],
            "peak_mag": None if peak_mag is None or not math.isfinite(peak_mag) else round(peak_mag, 3),
            "curves": curves,
        }
    except Exception as e:  # noqa: BLE001 - sncosmo raises many kinds; the vetter shows the message
        out["errors"]["model"] = f"{type(e).__name__}: {e}"
    out["seconds"] = round(time.perf_counter() - started, 3)
    return out
