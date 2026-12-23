# DOZYNKI
DOZYNKI is planned to be a unified, flexible, and fast tool for identifying scientifically valuable transients in immense alert streams.
The name DOZYNKI ("doh-ZHIN-kee", [dɔˈʐɨŋkʲi]) is inspired by the
[Polish/Slavic harvest festival](https://en.wikipedia.org/wiki/Do%C5%BCynki), reflecting the goal of harvesting scientific discoveries from the unprecedentedly large datasets provided by modern surveys like LSST and ZTF. By filtering and vetting, we will be able to find the "needle in the haystack" 

Created and currently managed by UCSC PhD student Jenna Karcheski. Please contact me at jkarches@ucsc.edu with any feedback or if you want to join the development team! 

Current pages:
- **[Vetter](#vetter-identify-transients-and-create-labels)** – label each object blind from the evidence
  (light curve, cutouts, field image, an independent crossmatch and host ranking), then see what the brokers
  think. Run it over a random sample, over a whole night, live, or over a list of objects you load.
- **[Filter lab](#filter-lab-filter-out-the-noise)** – build rejection filters by answering plain-language
  questions, and see what each one would throw away.
- **[Sky map](#sky-map)** – where the labeled classes and a filter's rejections fall on the sky.
- **[Similar](#similar-objects)** – a map of objects by their features, and any object's nearest neighbors.
- **[Compare](#compare-labels-against-brokers-and-each-other)** – confusion matrices between labelers and
  ALeRCE's classifiers.
- **[Jobs](#jobs-daily-reports)** – jobs that run every morning on last night: your saved filters, a watchlist recheck
  and ALeRCE's new high-probability supernovae, in one daily report ("12 new objects to vet"), in the app and on Slack.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env    # add Babamul token (optional) and your labeler name
.venv/bin/python -m dozynki   # http://127.0.0.1:8765 (landing page; vetter at /vet)
```
## Vetter: identify transients and create labels

![The vetter on a rising LSST source next to a faint galaxy, labeled transient, with the broker opinions and its labeled neighbors revealed](docs/images/vetter.webp)

1. **Sample** - "Sample random LSST" draws a uniform random set of ANTARES loci
   that have an LSST diaObject The seed and query are saved with every queued object.
2. **Blind pass** - the combined ZTF+LSST light curve
   (difference flux on a common nJy scale), ANTARES cutouts, a Legacy Survey DR10 field image, and an
   *independent* crossmatch (LS DR10 with photo-z and DLR host ranking, Gaia DR3,
   PS1, Milliquas, SIMBAD, NED, optional SkyBoT). **Load archival** under the light curve searches the
   position's archival photometry (5–30 s): ZTF data releases (IRSA) and Pan-STARRS1 DR2 single-epoch
   detections (MAST), total magnitudes for events that never reached TNS, drawn in the sci mag view.
3. **Reveal** – committing a label reveals broker opinions: ALeRCE
   classifier probabilities (each classifier version separately), Fink's per-alert
   classifier scores (CATS broad class, SuperNNova SN vs others, early SN Ia), LSST
   reliability / ZTF drb, ANTARES tags and catalog matches, Babamul flags and its
   ZTF association (flagged when it disagrees with ANTARES), and the object's YSE PZ transient,
   found by its TNS name (name, status, classification, redshift), for labelers who added their own YSE PZ login on
   their profile page. That transient's photometry is evidence: it is on the light curve (diamonds) from
   the blind pass on, and YSE PZ's archive flags (HST, JWST, Chandra, Spitzer) are badges in the crossmatch.
   Lasair's Sherlock contextual class (SN, NT, AGN, VS, CV, ...: from host and star catalogs, not the light
   curve) is fetched with the Lasair API token a labeler adds on their profile page. It's cached once per object
   and shown to everyone; an ordinary Lasair account gets 100 calls an hour, and a throttled fetch is retried
   after half an hour.
   SELDON, if set up (see **SELDON** below), runs when you press **Fit SELDON** (under the light curve, or in
   its panel): it fits the LSST, ZTF and YSE PZ light curves each on its own and all together, compares their
   class probabilities in a table, and draws the fit you pick (dashed; dotted for its 30-day forecast; shaded,
   its 68% uncertainty band) in the Diff mag and Diff flux views. The light curve opens in Diff mag; LSST sci mag is a click (or `f`) away.

   **Sources & fits** (next to Blind mode) switches outside sources and model fits off for you: YSE PZ, the
   archival light curves, each broker (ALeRCE, Fink, Lasair, Babamul), each fit (SELDON, SALT3) and each
   crossmatch catalog. It also picks which fits the light curve draws (SELDON, its 68% band, SALT3), as do the
   SELDON / SALT buttons above the light curve; fits never set the plot's zoom, the points do. A switched-off source is
   neither fetched for you nor shown to you, so a slow or unreachable one stops holding up your objects. Others
   still get it: a catalog you skip is filled in when someone who has it on opens the object, unless it has
   been labeled (its crossmatch then stays the evidence it was labeled with).

   **What a label keeps.** Once an object is labeled, what can be looked up again leaves the cache: the
   crossmatch drops its Legacy Survey list but keeps the best-ranked host's position, offset, DLR, magnitude,
   size and photo-z for the filter rules (the host you chose is saved whole in your label), and the archival
   search keeps only numbers per survey and band (count, median, scatter, typical error, dates), which is all
   the archival rules use. A labeled object is searched for those numbers in the background if nobody loaded
   its archival photometry. Reopening it looks Legacy Survey up again, and **Load to plot** searches the
   archival photometry again to draw it. The cache clean-up (every 6 hours) trims objects reopened since
   their label once they're `DOZYNKI_CACHE_DAYS` old, and drops other cached fetches nobody labeled, listed,
   watched or sampled at random after that long (default 4 days).
4. **Revise (optional)** – committing again stores a separate `revealed` label.
   Both are kept, so you can measure how much brokers shift your labels.

**Sampling a night.** "Sample night" queues the next N random objects (the count box) whose first ANTARES
alert came on one Rubin night (dayObs: noon to noon UTC). Batches are recorded in the `night_pulls` table, and the landing page's Coverage
card shows how much of each night has been vetted. Night samples are left out of the filter lab and
compare pages' default population, which is the uniform random sample.

**Coverage.** The landing page's Coverage card shows the share of LSST objects vetted, or of ZTF objects with the
LSST/ZTF switch (ZTF nights are UTC dates). Each night is a circle: bigger for more objects first alerting then,
darker for a larger share vetted, gold once all are. The first load of a fresh install counts every night, which takes a while; the card
fills in as it goes.

**Random and Filtered modes.** The vetter's mode switch picks what you see. *Random* is everything sampled,
as drawn. *Filtered* runs a whole night through a saved filter from the filter lab, so on a live night you vet only what passes.

To keep things running fast, the run (`nightrun.py`, table `night_runs`) has two stages:
1. The rules the locus listing answers run over the whole night at once: ANTARES applies detections,
   LSST solar-system association, declination, its catalog matches (bright stars, Gaia variables,
   Milliquas and galaxies at `max_sep` ≥ 1″) and the SCIMMA tag in its query, and Galactic latitude,
   ecliptic latitude and span run here on each listing (`rejection.LISTING_ES` / `LISTING_LOCAL`). This
   takes about 40 s for a 50,000-object night and gives "N of M pass".
2. Everything that passes is queued as `screening` in a random order, and a background thread (`screen.py`)
   fetches what the rules read, all of it stored by brokers: ANTARES's object, alerts and catalog matches,
   and ALeRCE only for a rule that reads it. Our own crossmatch (VizieR, SIMBAD, Legacy Survey, NED) waits
   until you open the object. It applies the whole filter and moves the object to `pending` or `filtered`. The rejecting step goes in
   `queue.screen_result` and every decision in `rejections`; an object that can't be fetched is kept
   (`screen_result` "error"). This runs at about 9 objects a second (8 workers), so a 30,000-object night is
   checked in ~1 hour, ahead of you as you vet.

The two modes have separate queues, so neither takes the other's objects; a random-mode sample that draws an object a filter
threw away takes it back into random mode, so Random stays random.

**Object lists.** "Load list" takes any objects, pasted or from a CSV/text file, one per line: an ANTARES alert
ID (`lsst:<diaSourceId>`, or `ztf_candidate:<candid>`), an LSST diaObjectId or bare diaSourceId, an ANTARES locus,
or RA and Dec (degrees or sexagesimal). Columns after the object are ignored. Coordinates and ZTF alerts take the
nearest LSST diaObject within the radius (1″ by default) from ALeRCE's cone search, since ANTARES v2's
`sky_distance` query currently fails on its side; when ANTARES's locus search is failing, an object's position comes
from ALeRCE and its locus is looked up when it is opened. Lines that can't be resolved are listed with the reason,
as are positions with more than one object in the radius and lines naming the same object. The *List* mode vets one
list's objects, including ones a filtered-mode run threw away, and the filter lab, sky map, similar and compare
pages can use a list as their population ("objects" picker). Lists are named and shared like saved filters
(tables `object_lists` and `list_members`, code in `lists.py`); objects new to the queue get source `object_list`,
and objects already queued keep their source and mode. Adding to a list you loaded keeps what is on it; deleting a
list keeps its objects and labels.

**TNS list.** "Build TNS list" in the same dialog lists every LSST object ANTARES has matched to a TNS public
object (its own crossmatch; nothing is downloaded from TNS), reads each match, and makes the shared list
"TNS classified (ANTARES match)", or "TNS (ANTARES match)" with "classified only" off. It then fetches each new
object's ANTARES payload, so it shows up on the similar page and in the filter rules right away. On
2026-10-30 that was 2,744 LSST objects, of which 232 had a TNS type (about half SN Ia), in about 4 minutes.
TNS reports skew bright and toward supernovae, so the list is a sample of TNS, not of the LSST stream; it stays
out of the random sample like any list. Vetting it blind still works (the blind view never shows ANTARES's
catalog matches), but the list's name says what it is. Code in `dozynki/tns.py`.

**Multiple classes.** Click (or press the digit) for the primary class; Shift+click
(or Shift+digit) adds "could also be" classes, e.g. primary *bogus* that could be a
*star*, or *AGN* that could be a nuclear *transient*. `is_real`/`is_transient` follow the
primary class; the export adds `alt_labels`, `possibly_real` and `possibly_transient`.

Keys: `1`–`6`, `0` class · Shift+digit alternative class · `w` watch · `Enter` commit · `n` next · `s` skip · `h` hostless · `f` cycle light-curve mode · `+`/`-` zoom.
Click anywhere near a source in the field image (the nearest one is picked) or a row of the host table to record the host.

**Detection offsets.** A polar plot of each detection's position
relative to the mean LSST position, colored by time, with the rms scatter and a same-night
motion estimate.

**Source classes.** Catalog matches are colored and could be:
star, galaxy, AGN/QSO, known SN/transient, unclassified. LS DR10 `type` gives star (PSF) or
galaxy (EXP/DEV/SER); a confident Gaia (significant parallax/proper motion), Milliquas, SIMBAD or
NED class within 1″ confirms or overrides it. Dashed outlines and a "?" mark uncertain classes
(PSF without a Gaia star, REX, Gaia without significant motion, SIMBAD candidates, disagreeing
catalogs); hover a marker or chip for the reasoning. The crossmatch panel lists everything within
1″ of the alert first. Colors and SIMBAD/NED type mappings live in `static/app.js`.

**Watchlist.** The "Watch for more data" flag parks an object (queue status `watch`).
"Recheck watchlist" re-polls ANTARES; objects with new alerts return to the queue, and
the next label is stored with phase `followup`. Un-toggle the flag to finish with it.

Label taxonomy, flags and hotkeys live in `dozynki/labels.py`.

### SELDON

[SELDON](https://github.com/skai-institute/seldon) (SkAI Institute, [arXiv:2603.04392](https://arxiv.org/abs/2603.04392))
is a neural-ODE autoencoder for sparse multiband light curves. DOZYNKI runs it locally through LINCC's
[hyrax_seldon](https://github.com/lincc-frameworks/hyrax_seldon), in an environment of its own so DOZYNKI's
stays free of torch: `dozynki/seldon_worker.py` loads the model once and answers DOZYNKI over a pipe
(`brokers/seldon.py`). When SELDON is served through SCIMMA, only that worker needs replacing.

```bash
~/miniconda3/bin/python3.13 -m venv .seldon-venv        # Python 3.12 or later
.seldon-venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.seldon-venv/bin/pip install "hyrax_seldon @ git+https://github.com/lincc-frameworks/hyrax_seldon"
.seldon-venv/bin/pip install --force-reinstall --no-deps torchvision --index-url https://download.pytorch.org/whl/cpu
```

The last line puts back the CPU torchvision that hyrax's dependencies replace. Trained weights and their
`hparams.yaml` are in [hyrax_lessons](https://github.com/lincc-frameworks/hyrax_lessons) (`seldon_model/`, via
git lfs); copy them to `data/seldon_model/` and set `SELDON_PYTHON` and `SELDON_WEIGHTS` in `.env`.

SELDON fits **difference** flux (it was trained on ELAsTiCC's difference-image FLUXCAL), never total (sci)
magnitudes. It is run on four light curves, so their fits can be compared:

| Fit | Points |
| --- | --- |
| LSST | ANTARES's LSST detections and Babamul's LSST forced photometry |
| ZTF | ANTARES's ZTF detections and Babamul's ZTF forced photometry |
| YSE PZ | your YSE PZ photometry (ZTF, ATLAS, Pan-STARRS, DECam...): its forced FLUXCAL, non-detections included, for each source whose FLUXCAL matches its magnitudes at zero point 27.5; otherwise its detections, flux from the magnitude |
| All together | the three, leaving out YSE PZ points that ANTARES or Babamul already gave |

Fluxes are in nJy, put on SELDON's FLUXCAL scale as hyrax_seldon's own Babamul consumer does, and sorted by MJD
and band. SELDON was trained on LSST's bands, but it describes every band by its transmission curve (its
encoder embeds the curve, and its decoder gives a band's flux as the decoded spectrum averaged over it), so
other filters are added from theirs: ZTF g/r/i, ATLAS c/o, Pan-STARRS1 g/r/i/z/y/w and DECam u/g/r/i/z/Y,
in `dozynki/seldon_filters/`. A copy of LSST g's own curve added this way gives exactly the built-in g fit.
A point in a filter without a curve there is left out, and the panel lists it. The curves come from the
[SVO Filter Profile Service](https://svo2.cab.inta-csic.es/theory/fps/) (Rodrigo et al. 2012, 2020; please
acknowledge it if you publish with them); `.venv/bin/python -m dozynki.brokers.seldon` fetches them again.
Mind that:

- It is given every point, however few or many. Training's `min_points` (32) and `max_length`/`max_points`
  (256) only shaped the training windows; the encoder (a recurrent ODE over the points) has no length limit,
  so neither is applied, and nothing is averaged or thinned.
- Filters other than LSST's are outside its training: compare their fits with the LSST one, don't take them alone.
- The shaded band is SELDON's 68% predictive interval, as it was trained to predict: 64 latents drawn from its
  posterior, each decoded with the error its uncertainty head (`uq_net`) predicts for each point, and the
  16th to 84th percentile of the result. The draws are seeded, so a light curve always gets the same band. In
  Diff mag a band that reaches zero flux runs off the faint edge, so the axis is set by the points and fit.
- Non-detections are fitted as what they are, measured fluxes near zero: Babamul's forced photometry and YSE PZ's
  FLUXCAL. ZTF alert upper limits are a magnitude with no flux, so SELDON can't use them. They are drawn on the
  light curve: in Diff mag as 5σ limits, in Diff flux as the measured flux (open diamonds for YSE PZ).
- YSE PZ files LSST photometry under P48/ZTF-Cam. A YSE PZ point matching an ANTARES LSST detection (same night
  to 0.001 d, same band letter, same magnitude to 0.01) is left out of the YSE PZ fit and the light curve.
- To fit only part of a light curve (the main peak, say, leaving out early detections you don't trust), zoom the
  plot to it and press **Fit shown range** under it: all four fits then use only the points in that MJD range,
  the time outside it is shaded, and the range stays with the object's fits until **Fit whole light curve**.
- Its redshift (the table's z, with its 68% range from the same draws) is inferred from the light curve alone;
  it was trained against the simulations' true redshifts, so treat it as a photometric estimate.
- It was trained on simulated supernova-like transients only. It has no AGN, star or bogus class, so it
  always picks a supernova type; a high fit χ²/point is the sign that the object isn't one it knows.
- Points at the same MJD (several bands in one visit) change its result with their order, so the order is
  fixed here; another tool sending them in another order gets slightly different numbers.
- It runs only when you press **Fit SELDON**, and only once opinions are shown (after your blind label in
  blind mode). The model starts in about 6 s the first time, then takes under a second a fit. Fits are cached
  for you (they include your YSE PZ photometry); a fit whose light curve has grown since is marked stale, and
  **Fit again** redoes only those.
- Fits are kept per model version (`SELDON_VERSION` in `.env`; default the checkpoint's folder/name), so a new
  model's fits sit beside the old ones, and each version is its own source on the compare page.
  `python -m dozynki.seldon_batch` fits every object you labeled transient (or "could also be"), from the cache.

### SALT3

**Fit SALT** fits the SALT3 SN Ia template (`brokers/salt.py`, [sncosmo](https://sncosmo.readthedocs.io)) to the
points SELDON's "all together" fit gets, in the filters sncosmo has, at TNS's redshift when TNS has one (else z is
fitted between 0.01 and 0.8). Only points within −20 to +50 rest-frame days of peak count. It runs in-process in
about 0.1 s (median over 150 of the labeled transients; 90% under 0.4 s); sncosmo's model and filter curves are
downloaded once into `data/sncosmo`. A χ²/dof well above 1 or a parameter on its bound (marked) means the light
curve isn't a normal SN Ia. Cached per labeler, stale when the light curve or TNS's redshift changes; drawn dash-dot.

## Filter lab: filter out the noise

![Building a filter with questions: each answer shows what it would drop, and the decision tree grows beside it](docs/images/filter-lab.webp)

Filter rules come from light curve, broker scores, and metadata brokers already store. Examples include:
- **Rubin pipeline measurements** of each LSST detection: difference-image extendedness, dipole flag,
  glint-trail flag, PSF-fit χ²/N, size relative to the PSF (too sharp or too large), failed
  measurement flags, SNR and trail length. New fetches keep them (`antares.get_locus` "lsst_details");
  objects cached earlier get them from "Fetch them" in the filter lab (`details.py`, a separate
  `lsst_details` cache kind, so labeled evidence is untouched). Until then those rules see no data.
- **ZTF's PS1 star/galaxy score** of the nearest Pan-STARRS1 source (`sgscore1`, `distpsnr1`).
- **ANTARES's catalog matches** (`antares.catalog_matches`, cache kind `antares_catalogs`, within
  about 1 arcsec): Gaia DR3 with parallax and proper motion for `gaia_star` (significant at 5σ, the same
  cut the crossmatch makes) and Milliquas for `milliquas_agn`, so a `max_sep` above about 1″ reaches no
  further than ANTARES's match. Objects cached earlier get them from "Fetch them" in the filter lab.
- **Position, brightness, color and rise**: declination limits for your site (`declination`, applied by
  ANTARES in the night query); brightest and latest difference magnitude (`faint`, `faint_now`, `bright`;
  not in the night query, since ANTARES's stored magnitudes mix in ZTF and total magnitudes); color from the latest LSST
  detections in any two bands within a day, scaled to the g − r it would be by the bands' wavelength gap
  (`red`, `blue`); days from first detection to the brightest
  (`long_rise`) and the fastest brightening in one band (`fast_rise` drops flares; `not_fast_rise` keeps only fast
  risers, dropping objects with no rate too).
- **Already in the template** (`in_template`): Rubin's forced flux at the source in the template
  (`templateFlux`) over the brightest difference flux. AGN and variable stars are bright in the template
  and change by a fraction. Together with `long_history` (detected over more than 100 days) and
  `alerce_stamp_agn` (ALeRCE's stamp classifier, broker output), these are the AGN cuts beyond Milliquas.
  Objects cached before template flux was kept get it from "Fetch them".
- **Archival history at the position** (`archival.py`, Pan-STARRS1 2009-2014 and ZTF data releases,
  total magnitudes within 1.5″): `ps1_persistent` (something was there in 2009-2014), `no_brighter_than_ps1`
  (the latest LSST total magnitude is within `min_delta` of Pan-STARRS1's in the same band: it looks as it
  did then) and `ztf_archival_variable` (ZTF's light curve scatters beyond its errors). The search takes
  5-30 s, so screening runs it only for a filter with one of these rules, and only after every other rule
  has kept the object.
- **TNS** through ANTARES's match: `tns_known` (already reported; applied in the night query),
  `not_tns_known` (only reported ones) and `tns_classified` (already typed). YSE PZ isn't used for filters:
  it needs each labeler's own login and looks objects up only by TNS name.
- **Nuclearity**: offset from the Legacy Survey host galaxy (lowest DLR within 10″) for `nuclear` and
  `not_nuclear` (keep only nuclear). Not broker data, but one quick Data Lab query (cache kind `ls_hosts`),
  made only when a filter uses these rules; objects with the full crossmatch use its host candidates.
  `antares_nuclear` is broker-only: ANTARES's SDSS galaxy, 2MASS extended or RC3 match (about 1″), or
  ZTF's nearest PS1 source being a galaxy. It's fast but sparse in the south.
- **ANTARES locus metadata**: its bright guide star and Gaia DR3 variability catalog matches (yes/no)
  and the SCIMMA quality-transient filter tag (broker output).

```bash
.venv/bin/python -m dozynki.evaluate --list-rules
.venv/bin/python -m dozynki.evaluate                       # default pipeline
.venv/bin/python -m dozynki.evaluate --pipeline cuts.json --target real
.venv/bin/python -m dozynki.evaluate --target transient:nuclear,agn --include-alt
```

**Filter lab.** `http://127.0.0.1:8765/rejection` (or the "Filter lab" tab)
- Pick the target from any class or transient subclass, optionally counting "could also be" classes.
- Toggle rules and edit thresholds; the metrics, the decision tree, the kept-by-class chart and
  the per-step table update as you type. Object IDs in the tree's lists open in the vetter
  (`/vet?object=<id>`).
- Sweep any threshold to plot completeness, purity and false-positive rate against
  it, then click a point to set it.

- **Build a filter with questions** walks through the rules one plain-language question at a time
  ("Drop objects sitting on a Gaia star?"), starting with what you want to keep. Each choice shows how many
  target and other objects it would throw away after your earlier answers, and the decision tree beside it
  grows as you answer. Questions, choices and their order live in `QUESTIONS` in `static/rejection.js`;
  a rule without an entry gets a generic yes/no question.
- **Decision tree** draws the pipeline as a cascade: each object falls to the first question it answers yes to.
  Bars show target vs other; click a box to list its objects.
- **Saved filters** are named pipelines stored in the `saved_pipelines` table, so every browser sees them.
  Save one from the pipeline card or at the end of the questionnaire, and load one back. The pipeline
  card shows which saved filter it came from and "(edited)" once it differs. The vetter's Filtered mode
  runs whole nights through one. On the command line:
  `.venv/bin/python -m dozynki.evaluate --saved "<name>"`.

Every step's decision is stored in the `rejections` table under the pipeline's version
hash, and each run writes `exports/rejection/<timestamp>/` (`report.txt`, `metrics.json`,
`decisions.csv` with the features behind each decision).

## Sky map

![Labeled classes in Galactic coordinates, with the filter lab pipeline's rejections faded](docs/images/sky-map.webp)

`http://127.0.0.1:8765/sky` (or the "Sky map" tab) plots every labeled object on a map in
equatorial, Galactic or ecliptic coordinates, colored by class. The filter lab's
current pipeline can be overlaid, fading what it rejects or coloring each object by the step that rejects it,
and the page follows your changes in the filter lab. Galactic and ecliptic latitude sliders try a latitude cut
and draw it on the map. Click a point to open it in the vetter. Code lives in `dozynki/sky.py`.

## Similar objects

![The feature map of everything queued, colored by label with TNS matches ringed, a transient (AT 2026aakh) selected, and its nearest labeled neighbors with their cutouts](docs/images/similar.webp)

`http://127.0.0.1:8765/similar` (or the "Similar" tab) shows which objects look alike, with no trained model.
Each object is a vector of the filter lab's features (`rejection.features()`) plus a few light-curve shape
numbers from the cached ANTARES points (peak flux, rise and fade time, last/peak flux, bands, difference minus
science magnitude). Features are transformed by hand (log for heavy tails), scaled by median and IQR and clipped
at 5σ, and never weighted or fit to labels, so "similar" means close in these features, not labeled the same.
Toggle feature groups in the header; broker scores (reliability, drb, SCIMMA tag), sky position and archival
history are off by default.

**Map: SELDON latent** places every object SELDON has fitted by its latent vector instead (the encoder's posterior
mean, 6 numbers for v1-epoch1086; each standardized), as a UMAP (neighborhoods kept, distances between clusters
not) or a PCA (axes listed as mixes of latent dimensions). Nearest neighbors are then nearest in the latent, and
points can be colored by SELDON's class. Most fitted objects aren't in the random sample: pick "everything queued".

- **Host galaxy** (catalog context): the Legacy Survey host's photo-z, r magnitude and half-light radius.
  Legacy Survey's −99 photo-z placeholder and photo-z intervals wider than 1 count as missing, as do
  magnitudes fainter than 25 (noise: DR10 reaches about 24.5 in r).
- **Archival history** (for objects whose archival search has run): Pan-STARRS1 detections at the position,
  its median r magnitude, how much brighter LSST is now than Pan-STARRS1 was in the same band, and the ZTF
  archive's scatter beyond its errors. Medians need 3+ Pan-STARRS1 points in one band and never mix bands,
  "now" is the median of LSST's latest night, and the ZTF scatter is from the median absolute deviation, so
  a stray detection or a few bad epochs don't become a value. A feature fewer than 5% of objects have is
  left out of the map.

- **Feature map**: the first two principal components, fit around missing values without filling them in
  (an object is placed from the features it has, and faded where that is mostly guesswork), colored by
  class, with the features that make up each axis. Click a point to select it.
- **Nearest neighbors**: the k closest labeled (or all) objects to the selected one, by the rms scaled
  difference over the features both have, so an object without Rubin details is compared on what it has. Each
  tile shows ANTARES's difference and science cutouts, the label, the distance, and the features it differs on
  most. `/similar?object=<id>` opens with an object selected.
- **Feature comparison**: the raw feature values of the selected object and its neighbors side by side.
- **TNS objects**: "color by TNS type" colors objects by the TNS type of the object ANTARES matched them to
  (SN-like, TDE, CV/nova, AGN, ... as `tns.py` maps them; unclassified TNS objects in gray), with unmatched
  objects as small gray dots; "Show" still picks objects by label. Colored by label, TNS objects are ringed.
  Tiles name the TNS object, linked to its TNS page. Matches are cached when an object is labeled, by "Check
  TNS", or by building the TNS list; they never enter the features.

Rubin pipeline measurements and ANTARES catalog matches are missing until fetched ("Fetch them" in the
filter lab), and neighbors are only as good as the features they share. Like the filter lab, only the uniform
random sample is used unless the "objects" picker says otherwise (everything queued, or an object list). Code lives in `dozynki/similar.py`.

## Compare: labels against brokers and each other

![Confusion matrix between a labeler's blind labels and an ALeRCE classifier](docs/images/compare.png)

`http://127.0.0.1:8765/compare` (or the "Compare" tab) draws a confusion matrix between
any two label sources: each labeler's first blind or latest labels, every ALeRCE
classifier found in the cache (top class), Fink's CATS broad class for the latest alert (mapped by
`FINK_CATS_CLASSES`; "Non-periodic" counts as AGN), Lasair's Sherlock class (`SHERLOCK_CLASSES`; ORPHAN and
UNCLEAR are left out), and TNS: the type of the TNS object ANTARES matched an object to,
mapped onto DOZYNKI classes and transient subclasses by `TNS_TYPES` in `dozynki/tns.py` (unclassified TNS
objects are left out and counted). Nothing is stored. Code lives in `dozynki/compare.py`.
- View all classes, or collapse to real vs not real, or transient vs not transient, or compare transient
  subclasses (SN-like, nuclear, CV/nova, fast) of objects both sources call transient. ALeRCE's transient
  classes map to subclasses too (`ALERCE_SUBCLASSES`); its generic "SN" and "Transient" don't.
- "Broker top p ≥" drops low-confidence ALeRCE and Fink calls; "incl. could-also-be" adds an accuracy
  that also accepts a match with an alternative class.
- A table scores every source against the reference. Click a matrix cell to list its objects,
  most confident broker calls first, with links into the vetter.
- Blind vs latest for the same labeler shows how much revealing broker opinions shifted your labels.
- Like the filter lab, only the uniform random sample is used unless the "objects" picker says otherwise (everything queued, or an object list).
- **SELDON's redshift against a measured one** sets SELDON's inferred z (pick the version and which fit) against
  TNS's spec-z, TNS's host redshift, the Legacy Survey host's spec-z or its photo-z ("spec-z" takes TNS, else TNS's
  host, else the LS host). The host is the best-ranked Legacy Survey candidate within 4 DLR, as the vetter picks it.
  Scores are in dz = (z_SELDON − z_ref)/(1 + z_ref): bias (median), NMAD, outliers (|dz| > 0.15) and how often the
  measured z is inside SELDON's 68% range, overall, by points fitted and by your latest label, with a scatter plot
  and the objects farthest off. Each fit is graded by how well its curve goes through the detections it was given
  (median |residual| in their own errors: good ≤ 2σ, fair ≤ 5σ, else poor; `seldon.fit_quality`), scored by grade,
  and the "fits" picker keeps only good (or good and fair) ones. The vetter's SELDON panel shows the same grade.
  `assemble.grade_seldon_fits()` grades fits made before grading existed. TNS redshifts are cached with an object's TNS match; matches cached before
  2026-12 lack them until the match is fetched again.

## Jobs: daily reports

The "Jobs" tab (`http://127.0.0.1:8765/daily`) sets up jobs that run every day at a time you pick, on last
night: the latest Rubin night that has ended (dayObs D once it is past 11:00 UTC on D+1). Each run is one report
whose headline counts what is new to vet, e.g. "12 new objects to vet" or "LSST produced no new alerts last night
(2026-11-02)". The report shows on the Jobs page and the Home page, the tab shows how many reports you haven't
read, and reports are posted to Slack. They are not emailed: that would mean keeping labelers' email addresses,
which are private information. For Slack, each labeler pastes their channel's incoming webhook on the Jobs page; it is stored encrypted with
the key that encrypts YSE PZ passwords and never sent back to the page (`DOZYNKI_SLACK_WEBHOOK` in `.env`,
`handle=<webhook URL>`, still works for a labeler who hasn't). A report on Slack shows your DOZYNKI handle (it
names your ALeRCE SN list), and the Jobs page says so next to the Slack option. "Send to
Slack" posts any finished report again. Guests have no jobs.

The Jobs card puts the time and Slack first, then your jobs, one line each; "Add a job" asks what kind of
job to run and shows only that kind's options (`JOBS` in `static/daily.js`).

**When a job can't run** (a broker down, the server stopped mid-run), a pop-up on every page lists what failed,
with "Rerun failed jobs": only those run again, now, into the same report (not posted to Slack again), and the
pop-up says how it went. "Dismiss" hides it for that report; failed reports on the Jobs page have the same button.

- **Saved filters**: the night goes through each one as Filtered mode's "run the whole night" does, unless that night
  has already been run through the same version of the filter, and the report waits (up to 3 hours) for the
  background check. It counts what passed and is left to vet.
- **Watchlist**: the "Recheck watchlist" button's job; objects with new alerts go back to your queue.
- **ALeRCE supernovae**: LSST objects first detected in the last few nights (3 by default) whose top class from
  ALeRCE's stamp classifier (`daily.SN_CLASSIFIER`) is SN at p ≥ 0.7, with 2+ detections. The most probable (200
  by default) go on your object list "ALeRCE SN · daily · <labeler>", to vet in List mode. On 2026-11-01 about 1,400
  objects passed p ≥ 0.7 and a quarter of those had 2+ detections. The list is picked by a broker, not
  a random sample, and it stays out of the filter lab's population like any list.

The scheduler is a thread in the server, so jobs run only while the server is up; a server started after the
time runs that day's jobs then, and a failed run is tried again after an hour. "Run now" runs them for any night.
From a terminal or a cron job, without the server:

```bash
.venv/bin/python -m dozynki.daily                     # last night, for DOZYNKI_LABELER (or --labeler <handle>), posted to Slack
.venv/bin/python -m dozynki.daily --night 2026-11-02 --no-slack
```

Settings are in `daily_settings` and reports in `daily_reports`; code in `dozynki/daily.py`.

## Export

The "Export" button (or `python -m dozynki.export`) writes `exports/<timestamp>/`:

- `labels.csv` – every label row, blind and revealed
- `objects.csv` – one row per object: final label, blind label,
  `changed_after_reveal`, selection metadata, crossmatch summary, and
  `broker_*` columns kept separate from the label
- `lightcurves.jsonl` – normalized photometry per object, one JSON line each

## Layout

```
dozynki/
  app.py            FastAPI endpoints
  compare.py        confusion matrices between label sources (labelers, ALeRCE, Fink, Lasair, TNS)
  tns.py            TNS via ANTARES's match: type mapping, cached matches, the TNS object list
  assemble.py       fetch + cache per object, evidence / opinion split
  sources.py        queue sources (selection functions): random sample, night samples
  lists.py          object lists: resolve alert IDs, diaObjectIds, loci and coordinates to LSST objects
  crossmatch.py     independent catalog crossmatch + DLR
  archival.py       archival light curves at the position: ZTF data releases, Pan-STARRS1 DR2
  switches.py       each labeler's data-source switches (the vetter's Sources)
  rejection.py      rejection rules; evaluate.py scores pipelines against labels
  nightrun.py       Filtered mode: run a night through a saved filter; screen.py checks it in the background
  daily.py          daily jobs (filters, watchlist, ALeRCE SN), their schedule, report and reruns; mail.py and
                    slack.py send it
  sky.py            sky map data
  similar.py        feature vectors, PCA map and nearest neighbors (similar-objects page)
  brokers/          antares.py, alerce.py, babamul_client.py, fink.py, lasair.py (Sherlock), yse.py (YSE PZ),
                    seldon.py (SELDON, run by seldon_worker.py in its own environment)
  seldon_filters/   transmission curves of the non-LSST filters SELDON is given (SVO Filter Profile Service)
  db.py             SQLite (data/dozynki.sqlite): queue, cache, labels
  export.py         training-set export
  labels.py         taxonomy
  static/           UI (vanilla JS + Plotly)
```

## Planned

- ALeRCE LSST forced photometry in the light curve
- Anomaly scoring stage for objects labeled real transients
- Import lists of objects/coordinates to crossmatch, filter, visualize

## AI disclosure

Much of DOZYNKI's code was written with Claude (Anthropic) through Claude Code, working from my design and
direction. I carefully and manually review and test everything that goes in. All bugs and breaks are my own.
