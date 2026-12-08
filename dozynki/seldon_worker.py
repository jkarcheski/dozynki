"""SELDON worker: runs SELDON on light curves sent by DOZYNKI (dozynki/brokers/seldon.py).

This script runs under SELDON's own Python environment (SELDON_PYTHON, e.g. .seldon-venv/bin/python with
hyrax_seldon installed), not DOZYNKI's: it imports nothing from DOZYNKI, and DOZYNKI never imports torch.
It loads the model once, then answers one JSON request per line on stdin with one JSON line on stdout.

    python seldon_worker.py <weights.ckpt> <hparams.yaml>

Request:  {"points": [{"mjd", "band", "flux", "flux_err", "detected"}, ...], "forecast_days": 30}
          flux and flux_err are LSST difference fluxes in nJy; band is one of u g r i z y.
Response: {"ok": true, "result": {...}} or {"ok": false, "error": "..."}

SELDON's own preprocessing is used unchanged (hyrax_seldon._seldon.preprocess, as HyraxSeldon runs it), on
points put into the terms of SELDON's ELAsTiCC training data as hyrax_seldon's Babamul LSST consumer does:
nJy scaled to FLUXCAL (zero point 27.5), PHOTFLAG 4096 for DIA detections and 0 for forced photometry.
"""

import json
import math
import sys

import numpy as np

#: nJy (AB zero point 31.4) to ELAsTiCC FLUXCAL (zero point 27.5), as hyrax_seldon.consumers.babamul_lsst.
NJY_TO_FLUXCAL = 10 ** (-0.4 * (31.4 - 27.5))
#: The ELAsTiCC PHOTFLAG bit SELDON reads as a detection.
DETECTION_PHOTFLAG = 4096
BANDS = ("u", "g", "r", "i", "z", "y")
GRID_POINTS = 200  # per band, for the drawn curve


def load(weights, hparams):
    import torch
    from hyrax_seldon import _seldon
    from hyrax_seldon.settings import SeldonSettings

    settings = SeldonSettings.from_config({"model": {"HyraxSeldon": {"seldon_config": hparams, "compile": False}}})
    model = _seldon.build_model(settings.model_params, compile=False)
    # A SELDON training run's Lightning checkpoint holds the model as "model", as HyraxSeldon loads it.
    state = torch.load(weights, map_location="cpu", weights_only=True)["state_dict"]
    model.load_state_dict({k.removeprefix("model."): v for k, v in state.items() if k.startswith("model.")})
    model.eval()
    return settings, model


def decoded_to_fluxcal(settings):
    """The function taking SELDON's decoded light curve to FLUXCAL, as the run's training loss does it.

    Input flux is normalized by the run's LightCurvePreprocessor: semilog, then divided by the run's maximum and
    shifted by -1/2. A run with exp_params inverse_scale_reconstruction false (as SELDON's energy-classifier
    experiments are trained) decodes semilog flux instead, which the loss first rescales to the normalized terms.
    """
    from TAE.datasets.preprocessing import MaxTransform, SemilogTransform, TransformPipeline

    semilog = SemilogTransform()
    scale = semilog.transform(settings.data_module.flux_stats["max"])
    pipeline = TransformPipeline(semilog, MaxTransform(max_value=scale))
    decodes_semilog = not settings.run_config.get("exp_params", {}).get("config", {}).get("inverse_scale_reconstruction", True)

    def convert(decoded):
        decoded = np.asarray(decoded, dtype=np.float64)
        normalized = (decoded + 0.5) / scale - 0.5 if decodes_semilog else decoded
        return np.asarray(pipeline.inverse_transform(normalized))

    return convert


def run(settings, model, request):
    import pandas as pd
    import torch
    from hyrax_seldon import _seldon

    dm = settings.data_module
    # the run's preprocessor settings, as the data module hands them to its LightCurvePreprocessor
    max_length, t_offset = dm.kwargs.get("max_length", 400), dm.kwargs.get("t_offset", 0.0)
    points = [p for p in request["points"] if p["band"] in BANDS and p["flux"] is not None and p["flux_err"]]
    # SELDON encodes at most max_length points, taking a random window of longer light curves: send the latest.
    points = sorted(points, key=lambda p: p["mjd"])[-max_length:]
    if len(points) < settings.min_points:
        return {"too_short": True, "n_points": len(points), "min_points": settings.min_points}

    mjd = np.array([p["mjd"] for p in points], dtype=np.float64)
    frame = pd.DataFrame({
        "MJD": [mjd],
        "FLUXCAL": [np.array([p["flux"] for p in points]) * NJY_TO_FLUXCAL],
        "FLUXCALERR": [np.array([p["flux_err"] for p in points]) * NJY_TO_FLUXCAL],
        "BAND": [np.array([p["band"] for p in points], dtype=str)],
        "PHOTFLAG": [np.array([DETECTION_PHOTFLAG if p["detected"] else 0 for p in points], dtype=np.int64)],
    })
    batch = {k: torch.from_numpy(v) for k, v in _seldon.preprocess(dm, frame).items()}

    with torch.no_grad():
        out = model(batch["x_input"], batch["time_full"], batch["band_idx"], batch["band_idx_full"],
                    mask=batch["pad_mask_part"])
        # Class probabilities from the posterior mean, not the random sample forward() predicts its class from.
        probs = model.predict_class(out["z_mean"], probs=True)[0].tolist()

        # SELDON's time axis: days since the first point the encoder sees, over t_max, plus t_offset. It starts
        # at the first point, so the drawn curve does too.
        t0, t_max = mjd.min(), dm.flux_stats["t_max"]
        to_t = lambda m: (np.asarray(m) - t0) / t_max + t_offset
        grid = np.linspace(mjd.min(), mjd.max() + float(request.get("forecast_days", 30)), GRID_POINTS)
        bands = sorted({p["band"] for p in points}, key=BANDS.index)
        band_idx = {b: dm.band_index_map[b] for b in bands}
        t = torch.tensor(np.tile(to_t(grid), len(bands)), dtype=torch.float32).reshape(1, -1, 1)
        b = torch.tensor(np.repeat([band_idx[x] for x in bands], len(grid)), dtype=torch.long).reshape(1, -1, 1)
        dense = model.decode(out["decoder_inputs"], t, b)
        dense = (dense[0] if isinstance(dense, tuple) else dense).reshape(-1).numpy()

    to_fluxcal = decoded_to_fluxcal(settings)
    dense_njy = (to_fluxcal(dense) / NJY_TO_FLUXCAL).reshape(len(bands), len(grid))

    # how well the curve goes through the points it was given, in their own errors
    at_points = np.array([np.interp(p["mjd"], grid, dense_njy[bands.index(p["band"])]) for p in points])
    flux = np.array([p["flux"] for p in points])
    err = np.array([p["flux_err"] for p in points])
    chi2 = float(np.mean(((flux - at_points) / err) ** 2))

    curves, peaks = {}, {}
    for i, band in enumerate(bands):
        curve = dense_njy[i]
        curves[band] = {"mjd": grid.round(3).tolist(), "flux": [round(float(f), 3) for f in curve]}
        k = int(np.argmax(curve))
        peak = float(curve[k])
        peaks[band] = {"mjd": round(float(grid[k]), 2), "flux": round(peak, 3),
                       "mag": round(31.4 - 2.5 * math.log10(peak), 3) if peak > 0 else None}

    n_classes = len(settings.class_names)
    return {
        "too_short": False,
        "n_points": len(points),
        "n_detections": int(batch["n_detections"][0]),
        "last_mjd": float(mjd.max()),
        "classes": dict(zip(settings.class_names, (round(p, 4) for p in probs[:n_classes]))),
        "other": round(sum(probs[n_classes:]), 4),  # the model's spare class slots, outside its class map
        "curves": curves,
        "peaks": peaks,
        "chi2_per_point": round(chi2, 3),
        "z_mean": [round(float(z), 4) for z in out["z_mean"][0]],
    }


def main():
    protocol = sys.stdout
    sys.stdout = sys.stderr  # SELDON and torch print; only responses go to the real stdout
    weights, hparams = sys.argv[1:3]
    try:
        settings, model = load(weights, hparams)
        ready = {"ok": True, "ready": True, "classes": settings.class_names, "min_points": settings.min_points}
    except Exception as e:
        ready = {"ok": False, "error": f"loading SELDON: {type(e).__name__}: {e}"}
    print(json.dumps(ready), file=protocol, flush=True)
    if not ready["ok"]:
        return
    for line in sys.stdin:
        try:
            reply = {"ok": True, "result": run(settings, model, json.loads(line))}
        except Exception as e:
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        print(json.dumps(reply), file=protocol, flush=True)


if __name__ == "__main__":
    main()
