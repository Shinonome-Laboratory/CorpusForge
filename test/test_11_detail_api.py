"""Tests for 11-detail-and-video-stream-api.

Tests:
- GET /api/corpus/detail/{video_id} returns nested paragraph+sentence JSON
- Video without paragraphs returns empty paragraphs
- Non-existent video returns 404
- GET /api/corpus/video/{video_id}/file returns 200 + video/mp4
- Range request returns 206 Partial Content
- Non-existent video file returns 404
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database import get_db

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"
STORAGE_DIR = PROJECT_ROOT / "../00-data/uploadvideo_test"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _truncate_all_tables():
    """Delete all rows from every table without removing the DB file."""
    if not DB_PATH.exists():
        return
    conn = get_db(str(DB_PATH))
    conn.execute("DELETE FROM asr_sentences")
    conn.execute("DELETE FROM corpus_paragraphs")
    conn.execute("DELETE FROM videos")
    conn.execute("DELETE FROM config")
    conn.commit()
    conn.close()


@pytest.fixture(autouse=True)
def clean_db_and_dirs():
    """Truncate database tables and remove uploaded dirs before each test."""
    import shutil

    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if (PROJECT_ROOT / "tmp_test").exists():
        shutil.rmtree(str(PROJECT_ROOT / "tmp_test"))
    yield
    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if (PROJECT_ROOT / "tmp_test").exists():
        shutil.rmtree(str(PROJECT_ROOT / "tmp_test"))


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app."""
    from main import app
    from fastapi.testclient import TestClient
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def sample_mp4():
    """Create a small 1-second test mp4 file using ffmpeg.

    Returns the path to the generated file. Caller responsible for cleanup.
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


def _seed_video_with_paragraphs(video_id):
    """Insert paragraphs and sentences for the given video_id directly into DB.

    Creates 2 paragraphs with 2 sentences each, then returns the expected
    detail structure.
    """
    conn = get_db(str(DB_PATH))

    # Insert paragraph 1
    cursor = conn.execute(
        """INSERT INTO corpus_paragraphs
           (video_id, paragraph_index, start_time, end_time, text)
           VALUES (?, 1, 0.0, 2.5, 'Paragraph one text')""",
        (video_id,),
    )
    para1_id = cursor.lastrowid

    # Insert paragraph 2
    cursor = conn.execute(
        """INSERT INTO corpus_paragraphs
           (video_id, paragraph_index, start_time, end_time, text)
           VALUES (?, 2, 3.0, 5.5, 'Paragraph two text')""",
        (video_id,),
    )
    para2_id = cursor.lastrowid

    # Insert sentences for paragraph 1
    conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 1, 0.0, 1.0, 'Sentence one')""",
        (video_id, para1_id),
    )
    conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 2, 1.0, 2.5, 'Sentence two')""",
        (video_id, para1_id),
    )

    # Insert sentences for paragraph 2
    conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 1, 3.0, 4.0, 'Sentence three')""",
        (video_id, para2_id),
    )
    conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 2, 4.0, 5.5, 'Sentence four')""",
        (video_id, para2_id),
    )

    conn.commit()
    conn.close()


def _upload_and_get_id(client, sample_mp4, filename="test_video.mp4"):
    """Helper: upload a video and return the video_id."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": (filename, f, "video/mp4")},
        )
    assert resp.status_code == 202, f"Upload failed: {resp.text}"
    return resp.json()["video_id"]


# ---------------------------------------------------------------------------
# 1. GET /api/corpus/detail/{video_id} - Detail API
# ---------------------------------------------------------------------------


def test_get_detail_returns_nested_json(client, sample_mp4):
    """GET /api/corpus/detail/{video_id} returns nested paragraph+sentence JSON.

    Structure: { video_id, video_name, status, paragraphs: [{ id, paragraph_index,
    start_time, end_time, text, sentences: [{ id, sentence_index, start_time,
    end_time, text }] }] }
    """
    video_id = _upload_and_get_id(client, sample_mp4)
    _seed_video_with_paragraphs(video_id)

    resp = client.get(f"/api/corpus/detail/{video_id}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    assert data["video_id"] == video_id
    assert data["video_name"] == "test_video.mp4"
    assert data["status"] == "pending"

    paragraphs = data["paragraphs"]
    assert isinstance(paragraphs, list)
    assert len(paragraphs) == 2

    # First paragraph
    p1 = paragraphs[0]
    assert p1["paragraph_index"] == 1
    assert p1["text"] == "Paragraph one text"
    assert "id" in p1
    assert "start_time" in p1
    assert "end_time" in p1

    p1_sentences = p1["sentences"]
    assert isinstance(p1_sentences, list)
    assert len(p1_sentences) == 2

    s1 = p1_sentences[0]
    assert s1["sentence_index"] == 1
    assert s1["text"] == "Sentence one"
    assert "id" in s1
    assert "start_time" in s1
    assert "end_time" in s1

    s2 = p1_sentences[1]
    assert s2["sentence_index"] == 2
    assert s2["text"] == "Sentence two"

    # Second paragraph
    p2 = paragraphs[1]
    assert p2["paragraph_index"] == 2
    assert p2["text"] == "Paragraph two text"

    p2_sentences = p2["sentences"]
    assert len(p2_sentences) == 2
    assert p2_sentences[0]["text"] == "Sentence three"
    assert p2_sentences[1]["text"] == "Sentence four"


def test_get_detail_no_paragraphs(client, sample_mp4):
    """Video without corpus_paragraphs returns empty paragraphs list."""
    video_id = _upload_and_get_id(client, sample_mp4)

    resp = client.get(f"/api/corpus/detail/{video_id}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    assert data["video_id"] == video_id
    assert data["video_name"] == "test_video.mp4"
    assert data["status"] == "pending"
    assert data["paragraphs"] == []


def test_get_detail_404(client):
    """GET /api/corpus/detail/{video_id} returns 404 for non-existent video."""
    resp = client.get("/api/corpus/detail/99999")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}: {resp.text}"


# ---------------------------------------------------------------------------
# 2. GET /api/corpus/video/{video_id}/file - Video File Stream API
# ---------------------------------------------------------------------------


def test_get_video_file_200(client, sample_mp4):
    """GET /api/corpus/video/{video_id}/file returns 200 with video/mp4 content type."""
    video_id = _upload_and_get_id(client, sample_mp4)

    resp = client.get(f"/api/corpus/video/{video_id}/file")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: headers={resp.headers}"
    assert "video/mp4" in resp.headers.get("content-type", ""), (
        f"Expected video/mp4, got {resp.headers.get('content-type')}"
    )
    # Check we got actual bytes back
    content = resp.content
    assert len(content) > 0, "Expected non-empty response body"


def test_get_video_file_range_206(client, sample_mp4):
    """Range request returns 206 Partial Content with correct Content-Range header."""
    video_id = _upload_and_get_id(client, sample_mp4)

    # First get the full file size
    resp_full = client.get(f"/api/corpus/video/{video_id}/file")
    full_size = len(resp_full.content)

    # Request first 100 bytes
    range_header = "bytes=0-99"
    resp = client.get(
        f"/api/corpus/video/{video_id}/file",
        headers={"Range": range_header},
    )
    assert resp.status_code == 206, (
        f"Expected 206, got {resp.status_code}: headers={resp.headers}"
    )

    content_range = resp.headers.get("content-range", "")
    assert f"bytes 0-99/{full_size}" in content_range, (
        f"Expected Content-Range like 'bytes 0-99/{full_size}', got '{content_range}'"
    )
    # For 100 bytes or file smaller than 100, verify content length matches
    expected_len = min(100, full_size)
    assert len(resp.content) == expected_len, (
        f"Expected {expected_len} bytes, got {len(resp.content)}"
    )


def test_get_video_file_404(client):
    """GET /api/corpus/video/{video_id}/file returns 404 for non-existent video."""
    resp = client.get("/api/corpus/video/99999/file")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}: {resp.text}"
