"""Point the app at an empty, throwaway data folder before anything imports it.

dozynki.db opens (and migrates) the database as soon as it is imported, so this has to happen first:
otherwise the tests would run against data/dozynki.sqlite.
"""

import atexit
import os
import shutil
import tempfile

os.environ["DOZYNKI_DATA_DIR"] = tempfile.mkdtemp(prefix="dozynki-tests-")
atexit.register(shutil.rmtree, os.environ["DOZYNKI_DATA_DIR"], ignore_errors=True)
os.environ["DOZYNKI_ACCOUNTS"] = "0"
os.environ["SELDON_PYTHON"] = ""  # never the real model, whatever .env says (load_dotenv keeps what is set)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_alerce_tns(monkeypatch):
    """Opening an object asks ALeRCE's TNS lookup when ANTARES has no match; tests never reach it unless they stub it."""
    from dozynki.brokers import alerce
    monkeypatch.setattr(alerce, "tns_matches", lambda ra, dec, dia_object_id=None: [])


@pytest.fixture(autouse=True)
def _no_euclid(monkeypatch, request):
    """The Euclid lookup asks ESA's archive and downloads Lasair's lens list: never reached in tests, which see an
    uncovered position (test_euclid.py tests the real function with its HTTP stubbed)."""
    if request.module.__name__.endswith("test_euclid"):
        return
    from dozynki import euclid
    monkeypatch.setattr(euclid, "lookup", lambda ra, dec: {"release": "DR1", "radius_arcsec": 5.0, "covered": False,
                                                           "tiles": [], "sources": [], "lenses": [], "error": None})
