"""Run SELDON on the objects a labeler has vetted, so its fits are there when they open the light curve and in
the compare page.

    python -m dozynki.seldon_batch                    # objects DOZYNKI_LABELER labeled transient (in any label)
    python -m dozynki.seldon_batch --labeler someone --all-classes --limit 50

Each object gets what "Fit SELDON" gives it in the vetter (assemble.load_seldon): a fit of its LSST, ZTF and
YSE PZ light curves each alone and all together, cached under config.SELDON_VERSION for that labeler. Only what
is already cached is used (ANTARES, Babamul and the labeler's YSE PZ match): nothing is fetched. A fit already
cached for the same light curve is kept, so the run can be stopped and started again.
"""

import argparse
import sys
import time

from . import assemble, config, db


def vetted(labeler, all_classes=False):
    """The labeler's labeled objects, newest label first; unless all_classes, only those any of their labels call
    a transient (as its class or as what it could also be)."""
    test = "" if all_classes else "AND (klass = 'transient' OR alt_classes LIKE '%\"transient\"%')"
    return [r["object_id"] for r in db.query(
        f"SELECT object_id, MAX(id) AS last FROM labels WHERE COALESCE(labeler, 'anonymous') = ? {test} "
        "GROUP BY object_id ORDER BY last DESC", (labeler,))]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--labeler", default=config.LABELER)
    ap.add_argument("--all-classes", action="store_true", help="every labeled object, not only the transients")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--refresh", action="store_true", help="fit again even where a fit is cached")
    args = ap.parse_args(argv)
    if not config.SELDON_ENABLED:
        sys.exit("SELDON isn't configured: set SELDON_PYTHON and SELDON_WEIGHTS in .env")
    ids = vetted(args.labeler, args.all_classes)[:args.limit or None]
    print(f"SELDON {config.SELDON_VERSION}: {len(ids)} objects of {args.labeler}", flush=True)
    t0, failed = time.monotonic(), 0
    for i, oid in enumerate(ids, 1):
        try:
            fits = assemble.load_seldon(oid, args.labeler, args.refresh)["fits"]
            errors = {k: f["errors"]["model"] for k, f in fits.items() if f["errors"].get("model")}
        except Exception as e:  # noqa: BLE001 - one object's trouble shouldn't end the run
            errors = {"object": str(e)}
        if errors:
            failed += 1
            print(f"  {oid}: {errors}", flush=True)
        if i % 25 == 0 or i == len(ids):
            rate = (time.monotonic() - t0) / i
            print(f"{i}/{len(ids)} done, {failed} with errors, {rate:.1f} s each, "
                  f"~{rate * (len(ids) - i) / 60:.0f} min left", flush=True)


if __name__ == "__main__":
    main()
