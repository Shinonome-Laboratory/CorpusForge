"""Tests for 02-video-upload-api.

Tests the POST /api/corpus/upload endpoint:
- Accepts multipart/form-data, saves .mp4 to video_storage_path
- Extracts duration via ffprobe and file_size
- INSERTs into videos table with status='pending'
- Returns 202 Accepted with { video_id }
- Same filename uses unique name to avoid overwrite
"""

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"
STORAGE_DIR = PROJECT_ROOT / "../00-data/uploadvideo_test"


@pytest.fixture(autouse=True)
def clean_db_and_storage():
    """Remove the SQLite database and uploaded videos before each test."""
    if DB_PATH.exists():
        DB_PATH.unlink()
    # Clean up any previously uploaded videos
    if STORAGE_DIR.exists():
        import shutil
        shutil.rmtree(str(STORAGE_DIR))
    yield
    if DB_PATH.exists():
        DB_PATH.unlink()
    if STORAGE_DIR.exists():
        import shutil
        shutil.rmtree(str(STORAGE_DIR))


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app defined in main.py."""
    from main import app

    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def sample_mp4():
    """Create a small 1-second test mp4 file using ffmpeg.

    Returns the path to the generated file. The caller is responsible for
    cleanup.
    """
    fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", "color=c=black:s=32x32:d=1",
            "-f", "lavfi",
            "-i", "anullsrc=r=44100:cl=mono",
            "-shortest",
            "-t", "1",
            tmp_path,
        ],
        check=True,
        capture_output=True,
    )
    yield Path(tmp_path)
    if os.path.exists(tmp_path):
        os.unlink(tmp_path)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_upload_returns_202(client, sample_mp4):
    """POST /api/corpus/upload with an mp4 file returns 202 Accepted."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("test_video.mp4", f, "video/mp4")},
        )
    assert resp.status_code == 202, f"Expected 202, got {resp.status_code}: {resp.text}"


def test_upload_returns_video_id(client, sample_mp4):
    """The response JSON contains a video_id key with an integer value."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("test_video.mp4", f, "video/mp4")},
        )
    data = resp.json()
    assert "video_id" in data, f"Response missing video_id: {data}"
    assert isinstance(data["video_id"], int), (
        f"video_id should be int, got {type(data['video_id'])}"
    )
    assert data["video_id"] > 0


def test_video_row_inserted_with_pending_status(client, sample_mp4):
    """The videos table gets a new row with status='pending'."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("test_video.mp4", f, "video/mp4")},
        )
    video_id = resp.json()["video_id"]

    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute(
        "SELECT id, name, path, duration, file_size, status, error_message "
        "FROM videos WHERE id = ?",
        (video_id,),
    ).fetchone()
    conn.close()

    assert row is not None, f"No row found for video_id={video_id}"
    row_id, name, path, duration, file_size, status, error_msg = row
    assert row_id == video_id
    assert name == "test_video.mp4"
    assert path is not None
    assert status == "pending", f"Expected status='pending', got '{status}'"
    assert error_msg is None, f"Expected error_message=NULL, got '{error_msg}'"


def test_duration_and_file_size_correct(client, sample_mp4):
    """duration (seconds) and file_size (bytes) match ffprobe output."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("test_video.mp4", f, "video/mp4")},
        )
    video_id = resp.json()["video_id"]

    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute(
        "SELECT duration, file_size FROM videos WHERE id = ?",
        (video_id,),
    ).fetchone()
    conn.close()

    db_duration, db_file_size = row
    # duration should be approximately 1.0 seconds (±0.1)
    assert db_duration is not None
    assert 0.9 <= db_duration <= 1.1, f"Expected ~1.0s duration, got {db_duration}"
    # file_size should be > 0
    assert db_file_size is not None
    assert db_file_size > 0, f"Expected positive file_size, got {db_file_size}"


def test_mp4_file_saved_to_storage_path(client, sample_mp4):
    """The uploaded .mp4 file exists in the video_storage_path directory."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("test_video.mp4", f, "video/mp4")},
        )
    video_id = resp.json()["video_id"]

    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute(
        "SELECT path FROM videos WHERE id = ?", (video_id,)
    ).fetchone()
    conn.close()

    stored_path = Path(row[0])
    # Path may be relative — resolve against PROJECT_ROOT
    if not stored_path.is_absolute():
        stored_path = PROJECT_ROOT / stored_path
    assert stored_path.exists(), f"File not found at {stored_path}"
    assert stored_path.suffix == ".mp4"
    # Verify it's actually inside the storage dir
    storage_abs = (PROJECT_ROOT / "../00-data/uploadvideo_test").resolve()
    assert stored_path.resolve().parent == storage_abs, (
        f"File {stored_path} not in storage dir {storage_abs}"
    )


def test_same_filename_uses_unique_name(client, sample_mp4):
    """Uploading a file with the same name twice creates a unique filename."""
    # First upload
    with open(sample_mp4, "rb") as f:
        resp1 = client.post(
            "/api/corpus/upload",
            files={"file": ("dup.mp4", f, "video/mp4")},
        )
    id1 = resp1.json()["video_id"]

    # Small delay so uploaded_at differs (for unique naming based on timestamp)
    time.sleep(0.1)

    # Second upload with same filename
    with open(sample_mp4, "rb") as f:
        resp2 = client.post(
            "/api/corpus/upload",
            files={"file": ("dup.mp4", f, "video/mp4")},
        )
    id2 = resp2.json()["video_id"]

    assert id1 != id2, "Should get two different video_ids"

    conn = sqlite3.connect(str(DB_PATH))
    path1, path2 = conn.execute(
        "SELECT path FROM videos WHERE id IN (?, ?) ORDER BY id",
        (id1, id2),
    ).fetchall()
    conn.close()

    assert path1[0] != path2[0], (
        f"Paths should differ: {path1[0]} == {path2[0]}"
    )
    # Both files should exist on disk
    for p in (path1[0], path2[0]):
        full = Path(p) if Path(p).is_absolute() else PROJECT_ROOT / p
        assert full.exists(), f"File not found: {full}"


def test_rejects_non_mp4_file(client):
    """Uploading a non-.mp4 file returns 400 Bad Request."""
    # Create a simple text file
    fd, tmp_path = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    Path(tmp_path).write_text("not a video")
    try:
        with open(tmp_path, "rb") as f:
            resp = client.post(
                "/api/corpus/upload",
                files={"file": ("test.txt", f, "text/plain")},
            )
        assert resp.status_code == 400, f"Expected 400, got {resp.status_code}"
    finally:
        os.unlink(tmp_path)


def test_rejects_request_without_file(client):
    """POST without a file returns 422 (FastAPI validation error)."""
    resp = client.post("/api/corpus/upload")
    assert resp.status_code == 422
