"""Tests for 04-config-crud-api.

Tests the config CRUD API: GET all config, PUT batch UPSERT, invalid key
rejection, and persistence across restarts.
"""

import os
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database import CONFIG_DEFAULTS

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"

ALL_VALID_KEYS = {
    "asr_model_size",
    "asr_device",
    "asr_language",
    "llm_endpoint",
    "llm_temperature",
    "llm_prompt",
    "video_storage_path",
}


@pytest.fixture(autouse=True)
def clean_db():
    """Remove the SQLite database file before each test so we always start
    from a pristine state (lifespan will recreate it)."""
    if DB_PATH.exists():
        DB_PATH.unlink()
    yield
    if DB_PATH.exists():
        DB_PATH.unlink()


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app defined in main.py."""
    from main import app

    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


# ---------------------------------------------------------------------------
# GET /api/corpus/config
# ---------------------------------------------------------------------------

def test_get_config_returns_all_defaults(client):
    """GET /api/corpus/config returns a JSON object with all 7 preset defaults."""
    expected = dict(CONFIG_DEFAULTS)
    resp = client.get("/api/corpus/config")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
    data = resp.json()
    assert isinstance(data, dict), f"Expected dict, got {type(data)}"

    # Verify all keys are present with their default values.
    for key, value in expected.items():
        assert data[key] == value, f"Config key '{key}': expected {value!r}, got {data.get(key)!r}"

    assert len(data) == len(expected), f"Expected exactly {len(expected)} keys, got {len(data)}"


def test_config_defaults_endpoint_matches_database_module(client):
    """GET /api/corpus/config-defaults mirrors database.CONFIG_DEFAULTS exactly.

    db-viewer renders this instead of keeping a local copy — the old
    hardcoded frontend copy had drifted to 7 stale keys, so the endpoint
    must always be byte-identical to the single source of truth.
    """
    resp = client.get("/api/corpus/config-defaults")
    assert resp.status_code == 200
    served = resp.json()["defaults"]
    assert [tuple(pair) for pair in served] == list(CONFIG_DEFAULTS)


# ---------------------------------------------------------------------------
# PUT /api/corpus/config — batch UPSERT
# ---------------------------------------------------------------------------

def test_put_config_writes_and_persists(client):
    """PUT /api/corpus/config writes new values and GET confirms them."""
    new_values = {
        "asr_model_size": "tiny",
        "llm_temperature": "0.8",
    }
    resp = client.put("/api/corpus/config", json=new_values)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"

    # Verify the updated keys are reflected via GET.
    get_resp = client.get("/api/corpus/config")
    data = get_resp.json()
    assert data["asr_model_size"] == "tiny"
    assert data["llm_temperature"] == "0.8"

    # Verify unchanged keys still hold their defaults.
    expected = dict(CONFIG_DEFAULTS)
    for key in ("asr_device", "asr_language", "llm_endpoint", "llm_prompt", "video_storage_path"):
        assert data[key] == expected[key], f"Unchanged key '{key}' should retain default {expected[key]!r}, got {data.get(key)!r}"


def test_put_config_invalid_key_returns_400(client):
    """Writing a key that is not one of the 7 valid keys returns 400."""
    resp = client.put("/api/corpus/config", json={"nonexistent_key": "value"})
    assert resp.status_code == 400, f"Expected 400, got {resp.status_code}"


def test_put_config_mixed_valid_and_invalid_returns_400(client):
    """Writing a mix of valid and invalid keys returns 400 (all-or-nothing)."""
    resp = client.put(
        "/api/corpus/config",
        json={"asr_model_size": "tiny", "bad_key": "oops"},
    )
    assert resp.status_code == 400, f"Expected 400, got {resp.status_code}"

    # Confirm the valid key was NOT written (atomic rejection).
    get_resp = client.get("/api/corpus/config")
    data = get_resp.json()
    expected_default = dict(CONFIG_DEFAULTS)["asr_model_size"]
    assert data["asr_model_size"] == expected_default, (
        f"Valid key should not have been written when invalid keys present "
        f"(expected default {expected_default!r}, got {data['asr_model_size']!r})"
    )


# ---------------------------------------------------------------------------
# Persistence across restarts
# ---------------------------------------------------------------------------

def test_config_persists_across_client_restarts(client):
    """Config values written via PUT survive creating a fresh TestClient."""
    # Step 1: Write a value.
    resp = client.put("/api/corpus/config", json={"asr_model_size": "turbo"})
    assert resp.status_code == 200

    # Step 2: Re-create the TestClient (simulates restart).
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client2:
        resp2 = client2.get("/api/corpus/config")
        data = resp2.json()
        assert data["asr_model_size"] == "turbo", (
            "Config value should persist across app restarts"
        )
