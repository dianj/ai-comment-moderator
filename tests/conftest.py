"""Shared fixtures: a fake LM Studio, a fresh database per test and the real app.

Environment variables must be set before `server` is imported, because it reads them at import time.
"""
import os
import socket
import sys
import tempfile
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_lmstudio import FakeLMStudio  # noqa: E402

ADMIN_TOKEN = "test-admin-token"
RATE_LIMIT = 5
CLIENT_SITE, CLIENT_KEY = "blog", "test-site-key-123456"

_TMP_DIR = tempfile.mkdtemp(prefix="moderator-tests-")
_FAKE = FakeLMStudio().start()
os.environ["MODERATOR_SKIP_DOTENV"] = "1"
os.environ["MODERATION_DB"] = os.path.join(_TMP_DIR, "test_moderation.db")
os.environ["LMSTUDIO_URL"] = _FAKE.base_url
os.environ["ADMIN_TOKEN"] = ADMIN_TOKEN
os.environ["RATE_LIMIT_PER_MINUTE"] = str(RATE_LIMIT)
os.environ["CLIENT_SITES"] = f"{CLIENT_SITE}:{CLIENT_KEY}"
os.environ["DECISION_GATE"] = "0"      # the gate's own tests switch it on (tests/test_gate.py)

from moderator import api, db  # noqa: E402  (must come after the environment is prepared)


def _remove_db(path):
    """A browser test can end while the page's last request still has the database open in a worker thread;
    Windows refuses to delete an open file, so wait for that request to finish (up to 5 s)."""
    for _ in range(100):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.05)
    os.remove(path)


@pytest.fixture(scope="session")
def fake_lm():
    yield _FAKE
    _FAKE.stop()


@pytest.fixture(autouse=True)
def clean_state(fake_lm):
    """Every test starts from the seeded demo comments, an empty script and a fresh rate limit."""
    fake_lm.reset()
    _remove_db(os.environ["MODERATION_DB"])
    db.init_db()
    api.rate_limiter.reset()
    api.site_limiter.reset()
    yield


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    return TestClient(api.app)


@pytest.fixture()
def admin_headers():
    return {"X-Admin-Token": ADMIN_TOKEN}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def app_url(fake_lm):
    """Run the real FastAPI app (uvicorn) in a background thread."""
    import uvicorn

    port = _free_port()
    uv = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not uv.started:
        if time.time() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    uv.should_exit = True
    thread.join(timeout=5)


def pytest_collection_modifyitems(items):
    """Browser tests last: Playwright's sync API leaves an event loop running in the main thread, after which
    asyncio.run() in the gate tests would fail."""
    items.sort(key=lambda item: "e2e" in item.nodeid.split("::")[0])
