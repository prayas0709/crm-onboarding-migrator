import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from migrator.client import CrmClient  # noqa: E402
from migrator.engine import Migrator  # noqa: E402
from migrator.store import Store  # noqa: E402
from sandbox.server import app  # noqa: E402

SOURCE = ROOT / "data" / "legacy_customers.csv"
MANIFEST = json.loads((ROOT / "data" / "manifest.json").read_text())


@pytest.fixture
def http():
    c = TestClient(app, headers={"Authorization": "Bearer sandbox-token"})
    c.post("/_admin/reset")
    c.post("/_admin/seed", json=json.loads((ROOT / "data" / "crm_preexisting.json").read_text()))
    return c


@pytest.fixture
def make(http, tmp_path):
    def _make(**kw):
        sleeps = []
        client = CrmClient(http, sleep=sleeps.append, **kw)
        store = Store(str(tmp_path / "m.db"))
        return Migrator(client, store, abort_after=kw.pop("abort_after", 5)), store, client, sleeps
    return _make
