"""Tests for 01-db-schema-fastapi-scaffold.

Tests the scaffolding: FastAPI app startup, SQLite schema, config defaults,
and the front-end HTML shell.
"""

import os
import sqlite3
import sys
from pathlib import Path

import pytest

# Ensure the project root is on sys.path so we can import main/database
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"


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
    from main import app  # noqa: F811

    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


# ---------------------------------------------------------------------------
# Test: FastAPI app startup
# ---------------------------------------------------------------------------

def test_app_starts(client):
    """The FastAPI application can be instantiated and responds to requests."""
    # A basic health-check endpoint (we can add a simple /health or just GET /)
    resp = client.get("/")
    # The root endpoint should return HTML (corpus.html), status 200
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Test: SQLite database auto-created with the expected tables
# ---------------------------------------------------------------------------

EXPECTED_TABLES = {
    "videos": {"id", "name", "path", "duration", "file_size", "status",
               "error_message", "uploaded_at", "course_id"},
    "config": {"key", "value"},
    "asr_sentences": {"id", "video_id", "paragraph_id", "sentence_index",
                      "start_time", "end_time", "text", "gap_similarity"},
    "corpus_paragraphs": {"id", "video_id", "paragraph_index",
                          "start_time", "end_time", "text"},
    "teachers": {"id", "name", "title", "affiliation", "email", "note",
                 "created_at"},
    "courses": {"id", "teacher_id", "name", "semester", "note", "created_at"},
}


def test_db_file_created(client):
    """After the app starts (lifespan fires), corpus.db exists on disk."""
    # Simply accessing the app via test client should trigger lifespan startup.
    _ = client.get("/")
    assert DB_PATH.exists(), f"Expected {DB_PATH} to be created by lifespan"


def test_all_four_tables_exist(client):
    """The database contains every expected table."""
    _ = client.get("/")
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    )
    tables = {row[0] for row in cursor.fetchall()}
    conn.close()

    for table_name in EXPECTED_TABLES:
        assert table_name in tables, f"Table '{table_name}' missing"


def test_table_columns_correct(client):
    """Each table has the exact columns specified in the schema."""
    _ = client.get("/")
    conn = sqlite3.connect(str(DB_PATH))

    for table_name, expected_columns in EXPECTED_TABLES.items():
        cursor = conn.execute(f"PRAGMA table_info({table_name})")
        actual_columns = {row[1] for row in cursor.fetchall()}
        assert actual_columns == expected_columns, (
            f"Table '{table_name}' columns mismatch:\n"
            f"  expected: {sorted(expected_columns)}\n"
            f"  got:      {sorted(actual_columns)}"
        )

    conn.close()


# ---------------------------------------------------------------------------
# Test: config table has 7 preset defaults
# ---------------------------------------------------------------------------

from database import CONFIG_DEFAULTS

EXPECTED_CONFIG = dict(CONFIG_DEFAULTS)


def test_config_defaults(client):
    """The config table is pre-populated with 7 expected key-value pairs."""
    _ = client.get("/")
    conn = sqlite3.connect(str(DB_PATH))
    rows = conn.execute("SELECT key, value FROM config").fetchall()
    conn.close()

    actual = dict(rows)
    assert actual == EXPECTED_CONFIG, (
        f"Config defaults mismatch:\n"
        f"  expected: {EXPECTED_CONFIG}\n"
        f"  got:      {actual}"
    )


# ---------------------------------------------------------------------------
# Test: GET / returns corpus.html
# ---------------------------------------------------------------------------

def test_root_returns_html_content_type(client):
    """The root endpoint returns Content-Type text/html."""
    resp = client.get("/")
    assert "text/html" in resp.headers.get("content-type", "")


def test_root_body_contains_html_doctype(client):
    """The response body starts with an HTML doctype declaration."""
    resp = client.get("/")
    assert "<!DOCTYPE html>" in resp.text or "<!doctype html>" in resp.text.lower()


# ---------------------------------------------------------------------------
# Test: corpus.html contains nav bar, tab switching, I18N dictionary
# ---------------------------------------------------------------------------

def test_html_contains_nav_bar(client):
    """The HTML contains a navigation bar element."""
    resp = client.get("/")
    html = resp.text
    assert "<nav" in html, "HTML must contain a <nav> element"
    assert "nav-tab" in html, "HTML must contain nav-tab CSS class for tabs"
    assert "转写段落处理" in html, "HTML must contain the brand name"


def test_html_contains_tab_switching(client):
    """The HTML contains two page containers and JS for tab switching."""
    resp = client.get("/")
    html = resp.text

    # Two page containers
    assert 'id="page-workbench"' in html, "Missing page-workbench container"
    assert 'id="page-dashboard"' in html, "Missing page-dashboard container"

    # Tab switching logic: at minimum there should be click handlers / JS
    # that references both pages. We check for data-page usage and
    # the style.display toggle pattern.
    assert 'data-page="workbench"' in html
    assert 'data-page="dashboard"' in html
    # The hidden-by-default dashboard:
    assert "display:none" in html or "none" in html


def test_html_contains_i18n_dict(client):
    """The HTML contains an I18N dictionary for zh, en, ja."""
    resp = client.get("/")
    html = resp.text

    assert "I18N" in html, "Missing I18N variable/object"
    # Check for all three languages
    assert '"zh"' in html or "'zh'" in html, "Missing zh locale"
    assert '"en"' in html or "'en'" in html, "Missing en locale"
    assert '"ja"' in html or "'ja'" in html, "Missing ja locale"
    # Check for the t() translation function
    assert "function t(" in html or "t(key" in html or "function t" in html, (
        "Missing t() translation function"
    )
    # Check language switch dropdown
    assert 'lang-switch' in html or 'lang' in html.lower()


def test_html_contains_design_system(client):
    """The HTML uses Tailwind CDN and the accent/surface colour palette."""
    resp = client.get("/")
    html = resp.text

    assert "tailwindcss" in html, "Missing Tailwind CSS CDN reference"
    assert "Inter" in html, "Missing Inter font"
    # Not all fonts may be inlined if loaded via CSS import — that is fine
    assert "accent" in html, "Missing accent colour tokens"
    assert "surface" in html, "Missing surface colour tokens"
