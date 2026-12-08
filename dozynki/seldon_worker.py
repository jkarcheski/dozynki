"""SELDON worker: runs SELDON on light curves sent by DOZYNKI (dozynki/brokers/seldon.py).

This script runs under SELDON's own Python environment (SELDON_PYTHON, e.g. .seldon-venv/bin/python with
hyrax_seldon installed), not DOZYNKI's: it imports nothing from DOZYNKI, and DOZYNKI never imports torch.
It loads the model once, then answers one JSON request per line on stdin with one JSON line on stdout.

    python seldon_worker.py <weights.ckpt> <hparams.yaml> [<filter folder>]

Request:  {"points": [{"mjd", "band", "flux", "flux_err", "detected"}, ...], "forecast_days": 30}
          flux and flux_err are AB difference fluxes in nJy; band is one of the model's bands (LSST u g r i z y)
          or a filter added from the filter folder (its file name, e.g. ztf_g for ztf_g.dat).
Response: {"ok": true, "result": {...}} or {"ok": false, "error": "..."}

SELDON describes each band by its transmission curve: the encoder embeds the curve, and the decoder gives a
band's flux as the decoded spectrum averaged over it (int T S lambda / int T lambda). So a filter it wasn't
trained on (ZTF, ATLAS, Pan-STARRS1, DECam) is added from its transmission curve, a two-column file of
wavelength in Angstrom and throughput (any normalization), as an extra row of both embeddings.

The run's min_points (32) and max_length/max_points (256) are training settings, not limits of the model (its
encoder is a recurrent ODE over the points, of any length), so neither is applied: every point is encoded.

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
BAND_SAMPLES = 64  # draws for the uncertainty band
BAND_CHUNK = 4  # draws decoded at once: each holds the decoder's whole spectrum grid (2048 wavelengths a point)
BAND_GRID_POINTS = 50  # per band: the band is drawn on this coarser grid, then interpolated to the curve's
BAND_PERCENTILES = (16, 84)  # the band drawn: the central 68% of those draws


def add_filters(settings, model, folder):
    """Add each filter in folder (<band>.dat) the model doesn't know to its band map and band embeddings."""
    import torch
    from pathlib import Path
    from TAE.models.embeddings import BandPassEmbedding

    band_map = settings.data_module.band_index_map
    new = []
    for f in sorted(Path(folder).glob("*.dat")) if folder else []:
        if f.stem in band_map:
            continue
        wave, trans = np.loadtxt(f, unpack=True, usecols=(0, 1))
        order = np.argsort(wave)
        new.append((f.stem, wave[order] / 1e4, trans[order]))  # Angstrom to microns, the bandpasses' unit
    if not new:
        return []
    embeddings = [m for m in model.modules() if isinstance(m, BandPassEmbedding)]
    first = embeddings[0].emb.num_embeddings
    for m in embeddings:
        assert m.emb.num_embeddings == first and m.bandpass.unit == "microns"
        grid = m.lambda_grid.reshape(-1).numpy() / m.lambda_scale
        rows = []
        for _, wave, trans in new:  # as BandPassEmbedding._register_embedding builds a row
            row = np.interp(grid, wave, trans, left=0.0, right=0.0).astype(np.float32)
            if m.max_norm and row.max() > 0:
                row = row / row.max()
            row = torch.from_numpy(row)
            rows.append(torch.log(row).clamp_min(-44.0) if m.logscale else row)
        weight = torch.cat([m.emb.weight.detach(), torch.stack(rows)])
        m.emb = torch.nn.Embedding.from_pretrained(weight, freeze=True)
        m.num_bands = weight.shape[0]
    dm = settings.data_module
    for i, (band, _, _) in enumerate(new):
        band_map[band] = first + i
        if dm.band_weights is not None:
            dm.band_weights[first + i] = 1.0  # the training loss's per-band weight; unused when fitting
    band_map.num_bands = first + len(new)
    return [band for band, _, _ in new]


def load(weights, hparams, filters=None):
    import torch
    from hyrax_seldon import _seldon
    from hyrax_seldon.settings import SeldonSettings

    settings = SeldonSettings.from_config({"model": {"HyraxSeldon": {"seldon_config": hparams, "compile": False}}})
    model = _seldon.build_model(settings.model_params, compile=False)
    # A SELDON training run's Lightning checkpoint holds the model as "model", as HyraxSeldon loads it.
    state = torch.load(weights, map_location="cpu", weights_only=True)["state_dict"]
    model.load_state_dict({k.removeprefix("model."): v for k, v in state.items() if k.startswith("model.")})
    model.eval()
    add_filters(settings, model, filters)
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

    def convert(decoded, error=None):
        """FLUXCAL, or (FLUXCAL, its error) for decoded's error as the uq_net predicts it, propagated as in the
        loss (the rescaling, then each transform's derivative)."""
        decoded = np.asarray(decoded, dtype=np.float64)
        normalized = (decoded + 0.5) / scale - 0.5 if decodes_semilog else decoded
        if error is None:
            return np.asarray(pipeline.inverse_transform(normalized))
        error = np.asarray(error, dtype=np.float64)
        flux, flux_err = pipeline.inverse_transform(normalized, error / scale if decodes_semilog else error)
        return np.asarray(flux), np.asarray(flux_err)

    return convert


def predictive_draws(model, out, t, b):
    """BAND_SAMPLES decoded curves on the grid (t, b), each from a latent drawn from SELDON's posterior, with the
    error its uq_net predicts for each point (decoder units; zero for a model without one), and each draw's
    redshift. Seeded, so a light curve always gets the same band."""
    import torch
    import torch.nn.functional as F

    torch.manual_seed(0)
    z_all = model.approximate_posterior.sample(out["z_mean"].expand(BAND_SAMPLES, -1),
                                               out["z_sigma"].expand(BAND_SAMPLES, -1))
    redshifts = redshift_of(model, z_all)
    decoded_all, error_all = [], []
    for z in z_all.split(BAND_CHUNK):
        k = len(z)
        tk, bk = t.expand(k, -1, -1), b.expand(k, -1, -1)
        decoded = model.decode(z, tk, bk)
        decoded = decoded[0] if isinstance(decoded, tuple) else decoded
        if getattr(model, "uq_net", None) is None:
            error = torch.zeros_like(decoded)
        else:
            error = F.softplus(model.uq_net(torch.cat(
                [decoded, model.decoder.band_emb(bk[:, :, 0]), z[:, None, :].expand(-1, decoded.shape[1], -1), tk],
                dim=-1)))
        decoded_all.append(decoded.reshape(k, -1).numpy())
        error_all.append(error.reshape(k, -1).numpy())
    return np.concatenate(decoded_all), np.concatenate(error_all), redshifts


def redshift_of(model, z):
    """The redshift SELDON's decoder infers from latents z (trained against the simulations' true redshifts),
    or None for a decoder without one."""
    get_params = getattr(model.decoder, "get_params", None)
    if get_params is None:
        return None
    redshift = get_params(z).get("redshift")
    return None if redshift is None else redshift.reshape(len(z), -1).mean(-1).numpy()


def run(settings, model, request):
    import pandas as pd
    import torch
    from hyrax_seldon import _seldon

    dm = settings.data_module
    # the run's preprocessor settings, as the data module hands them to its LightCurvePreprocessor
    t_offset = dm.kwargs.get("t_offset", 0.0)
    known = dm.band_index_map
    skipped = {}
    for p in request["points"]:
        if p["band"] not in known:
            skipped[p["band"]] = skipped.get(p["band"], 0) + 1
    given = sorted((p for p in request["points"] if p["band"] in known and p["flux"] is not None and p["flux_err"]),
                   key=lambda p: (p["mjd"], p["band"]))
    if not given:
        return {"no_points": True, "skipped_bands": skipped}
    points = given
    # max_length and max_points only bound training's windows: SELDON's preprocessor would take a random window
    # of max_length points and encode at most max_points of it, so both are set to this light curve's length
    dm.kwargs["max_length"] = dm.max_points = max(len(points), 1)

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
        bands = sorted({p["band"] for p in given}, key=lambda b: (BANDS.index(b) if b in BANDS else len(BANDS), b))
        band_idx = {b: known[b] for b in bands}
        t = torch.tensor(np.tile(to_t(grid), len(bands)), dtype=torch.float32).reshape(1, -1, 1)
        b = torch.tensor(np.repeat([band_idx[x] for x in bands], len(grid)), dtype=torch.long).reshape(1, -1, 1)
        dense = model.decode(out["decoder_inputs"], t, b)
        dense = (dense[0] if isinstance(dense, tuple) else dense).reshape(-1).numpy()
        band_grid = np.linspace(grid[0], grid[-1], BAND_GRID_POINTS)
        tb = torch.tensor(np.tile(to_t(band_grid), len(bands)), dtype=torch.float32).reshape(1, -1, 1)
        bb = torch.tensor(np.repeat([band_idx[x] for x in bands], len(band_grid)), dtype=torch.long).reshape(1, -1, 1)
        draws, draw_err, z_draws = predictive_draws(model, out, tb, bb)
        z_fit = redshift_of(model, out["z_mean"])

    to_fluxcal = decoded_to_fluxcal(settings)
    dense_njy = (to_fluxcal(dense) / NJY_TO_FLUXCAL).reshape(len(bands), len(grid))
    # the uncertainty band: SELDON's predictive distribution as it was trained (Gaussian, variance the points'
    # own plus the uq_net's), with the latent drawn from its posterior; the 16th to 84th percentile of the draws
    flux_k, err_k = to_fluxcal(draws, draw_err)
    rng = np.random.default_rng(0)
    sampled = (flux_k + rng.standard_normal(flux_k.shape) * err_k) / NJY_TO_FLUXCAL
    lo, hi = np.percentile(sampled, BAND_PERCENTILES, axis=0)
    lo = np.array([np.interp(grid, band_grid, row) for row in lo.reshape(len(bands), len(band_grid))])
    hi = np.array([np.interp(grid, band_grid, row) for row in hi.reshape(len(bands), len(band_grid))])

    # how well the curve goes through the points it was given, in their own errors
    at_points = np.array([np.interp(p["mjd"], grid, dense_njy[bands.index(p["band"])]) for p in given])
    flux = np.array([p["flux"] for p in given])
    err = np.array([p["flux_err"] for p in given])
    chi2 = float(np.mean(((flux - at_points) / err) ** 2))

    curves, peaks = {}, {}
    for i, band in enumerate(bands):
        curve = dense_njy[i]
        curves[band] = {"mjd": grid.round(3).tolist(), "flux": [round(float(f), 3) for f in curve],
                        "lo": [round(float(f), 3) for f in lo[i]], "hi": [round(float(f), 3) for f in hi[i]]}
        k = int(np.argmax(curve))
        peak = float(curve[k])
        peaks[band] = {"mjd": round(float(grid[k]), 2), "flux": round(peak, 3),
                       "mag": round(31.4 - 2.5 * math.log10(peak), 3) if peak > 0 else None}

    n_classes = len(settings.class_names)
    return {
        "n_points": len(points),
        "n_given": len(given),
        "n_nondetections": sum(not p["detected"] for p in given),
        "redshift": None if z_fit is None else {
            "z": round(float(z_fit[0]), 4),
            **dict(zip(("lo", "hi"), (round(float(v), 4) for v in np.percentile(z_draws, BAND_PERCENTILES))))},
        "min_points": settings.min_points,  # what SELDON was trained with; fewer points fit less reliably
        "skipped_bands": skipped,
        "n_detections": int(batch["n_detections"][0]),
        "last_mjd": float(max(p["mjd"] for p in given)),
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
    filters = sys.argv[3] if len(sys.argv) > 3 else None
    try:
        settings, model = load(weights, hparams, filters)
        # fit any number of points: the encoder asserts min_points, which the preprocessor is given from here
        settings.data_module.min_points = 1
        ready = {"ok": True, "ready": True, "classes": settings.class_names, "min_points": settings.min_points,
                 "bands": sorted(settings.data_module.band_index_map)}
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
