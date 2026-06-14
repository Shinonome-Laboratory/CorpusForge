"""Tests for 17-delete-reprocess.

Tests DELETE /api/corpus/video/{video_id} and
POST /api/corpus/reprocess/{video_id}.

Covers:
- DELETE done video -> DB rows disappear + .mp4 file deleted
- DELETE processing video -> first abort, then delete
- DELETE nonexistent video -> 404
- POST reprocess returns 202 + status reset to pending
- reprocess clears old asr_sentences and corpus_paragraphs
- reprocess on nonexistent video -> 404
- reprocess does NOT push to queue (status stays pending)
"""

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database import get_db

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"
STORAGE_DIR = PROJECT_ROOT / "../00-data/uploadvideo_test"
TMP_DIR = PROJECT_ROOT / "tmp_test"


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


def _seed_done_video(video_id: int, mp4_path: Path):
    """Populate a 'done' video with asr_sentences and corpus_paragraphs.

    Also updates the videos row to status='done' with a valid path.
    """
    conn = get_db(str(DB_PATH))
    rel_path = str(mp4_path.relative_to(PROJECT_ROOT)).replace(os.sep, "/")
    conn.execute(
        "UPDATE videos SET status='done', path=? WHERE id=?",
        (rel_path, video_id),
    )
    conn.execute(
        "INSERT INTO asr_sentences (video_id, paragraph_id, sentence_index, "
        "start_time, end_time, text) VALUES (?, NULL, 1, 0.0, 1.5, 'hello')",
        (video_id,),
    )
    conn.execute(
        "INSERT INTO asr_sentences (video_id, paragraph_id, sentence_index, "
        "start_time, end_time, text) VALUES (?, NULL, 2, 1.5, 3.0, 'world')",
        (video_id,),
    )
    cursor = conn.execute(
        "INSERT INTO corpus_paragraphs (video_id, paragraph_index, start_time, "
        "end_time, text) VALUES (?, 1, 0.0, 3.0, 'hello world')",
        (video_id,),
    )
    para_id = cursor.lastrowid
    conn.execute(
        "UPDATE asr_sentences SET paragraph_id=? WHERE video_id=?",
        (para_id, video_id),
    )
    conn.commit()
    conn.close()


@pytest.fixture(autouse=True)
def clean_db_and_dirs():
    """Truncate database tables and remove uploaded / tmp dirs before each test."""
    import shutil

    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if TMP_DIR.exists():
        shutil.rmtree(str(TMP_DIR))
    # Clear the cancel set and Whisper cache between tests.
    import main

    if hasattr(main, "_cancel_set"):
        main._cancel_set.clear()
    main._whisper_model = None
    main._whisper_model_config = None
    main._whisper_engine = None
    main._embedding_model = None
    main._embedding_model_name = None
    yield
    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if TMP_DIR.exists():
        shutil.rmtree(str(TMP_DIR))
    if hasattr(main, "_cancel_set"):
        main._cancel_set.clear()


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app defined in main.py."""
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def sample_mp4():
    """Create a small 1-second test mp4 file using ffmpeg."""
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


def upload_video(client, sample_mp4, filename="test_video.mp4"):
    """Helper: upload a video and return the video_id."""
    with open(sample_mp4, "rb") as f:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": (filename, f, "video/mp4")},
        )
    assert resp.status_code == 202, f"Upload failed: {resp.text}"
    return resp.json()["video_id"]


def _get_stored_mp4_path(video_id: int) -> Path:
    """Return the absolute path to the stored .mp4 file for a given video_id."""
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT path FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()
    if not row or not row["path"]:
        return None
    p = Path(row["path"])
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


# ---------------------------------------------------------------------------
# Tests: DELETE /api/corpus/video/{video_id}
# ---------------------------------------------------------------------------


def test_delete_done_video_returns_200(client, sample_mp4):
    """DELETE a 'done' video returns 200."""
    video_id = upload_video(client, sample_mp4, "delete_test.mp4")
    mp4_path = _get_stored_mp4_path(video_id)
    assert mp4_path is not None
    _seed_done_video(video_id, mp4_path)

    resp = client.delete(f"/api/corpus/video/{video_id}")
    assert resp.status_code == 200, (
        f"Expected 200, got {resp.status_code}: {resp.text}"
    )


def test_delete_done_video_removes_db_rows(client, sample_mp4):
    """DELETE a 'done' video removes videos, asr_sentences, and corpus_paragraphs rows."""
    video_id = upload_video(client, sample_mp4, "delete_rows_test.mp4")
    mp4_path = _get_stored_mp4_path(video_id)
    _seed_done_video(video_id, mp4_path)

    # Verify rows exist before delete.
    conn = get_db(str(DB_PATH))
    v = conn.execute("SELECT id FROM videos WHERE id=?", (video_id,)).fetchone()
    a = conn.execute(
        "SELECT COUNT(*) AS cnt FROM asr_sentences WHERE video_id=?", (video_id,)
    ).fetchone()
    p = conn.execute(
        "SELECT COUNT(*) AS cnt FROM corpus_paragraphs WHERE video_id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert v is not None
    assert a["cnt"] == 2
    assert p["cnt"] == 1

    resp = client.delete(f"/api/corpus/video/{video_id}")
    assert resp.status_code == 200

    # Verify all rows are gone.
    conn = get_db(str(DB_PATH))
    v2 = conn.execute("SELECT id FROM videos WHERE id=?", (video_id,)).fetchone()
    a2 = conn.execute(
        "SELECT COUNT(*) AS cnt FROM asr_sentences WHERE video_id=?", (video_id,)
    ).fetchone()
    p2 = conn.execute(
        "SELECT COUNT(*) AS cnt FROM corpus_paragraphs WHERE video_id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert v2 is None, "videos row should be deleted"
    assert a2["cnt"] == 0, f"asr_sentences should be 0, got {a2['cnt']}"
    assert p2["cnt"] == 0, f"corpus_paragraphs should be 0, got {p2['cnt']}"


def test_delete_done_video_removes_mp4_file(client, sample_mp4):
    """DELETE a 'done' video removes the .mp4 file from disk."""
    video_id = upload_video(client, sample_mp4, "delete_file_test.mp4")
    mp4_path = _get_stored_mp4_path(video_id)
    _seed_done_video(video_id, mp4_path)

    assert mp4_path.exists(), f"mp4 file should exist before delete: {mp4_path}"

    resp = client.delete(f"/api/corpus/video/{video_id}")
    assert resp.status_code == 200

    assert not mp4_path.exists(), f"mp4 file should be removed after delete: {mp4_path}"


def test_delete_processing_video_aborts_then_deletes(client, sample_mp4):
    """DELETE a 'processing' video first aborts (resets to pending), then deletes.

    The stop logic must run first: clear asr/corpus rows, reset status.
    Then the delete endpoint removes everything including the mp4 file.
    """
    video_id = upload_video(client, sample_mp4, "delete_processing_test.mp4")
    mp4_path = _get_stored_mp4_path(video_id)

    # Pre-seed some asr data so we can verify stop logic clears it.
    conn = get_db(str(DB_PATH))
    conn.execute(
        "INSERT INTO asr_sentences (video_id, paragraph_id, sentence_index, "
        "start_time, end_time, text) VALUES (?, NULL, 0, 0.0, 1.0, 'test')",
        (video_id,),
    )
    conn.execute(
        "UPDATE videos SET status='processing' WHERE id=?", (video_id,)
    )
    conn.commit()
    conn.close()

    resp = client.delete(f"/api/corpus/video/{video_id}")
    assert resp.status_code == 200, (
        f"Expected 200, got {resp.status_code}: {resp.text}"
    )

    # After delete, all rows should be gone.
    conn = get_db(str(DB_PATH))
    v = conn.execute("SELECT id FROM videos WHERE id=?", (video_id,)).fetchone()
    a = conn.execute(
        "SELECT COUNT(*) AS cnt FROM asr_sentences WHERE video_id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert v is None, "videos row should be deleted"
    assert a["cnt"] == 0, "asr_sentences should be cleared"

    # mp4 file should be removed.
    assert not mp4_path.exists(), f"mp4 file should be removed: {mp4_path}"


def test_delete_nonexistent_video_returns_404(client):
    """DELETE a nonexistent video returns 404."""
    resp = client.delete("/api/corpus/video/99999")
    assert resp.status_code == 404, (
        f"Expected 404, got {resp.status_code}: {resp.text}"
    )


# ---------------------------------------------------------------------------
# Tests: POST /api/corpus/reprocess/{video_id}
# ---------------------------------------------------------------------------


def test_reprocess_returns_202(client, sample_mp4):
    """POST /api/corpus/reprocess/{video_id} returns 202."""
    video_id = upload_video(client, sample_mp4, "reprocess_test.mp4")

    # Set status to failed with error_message and seed data.
    conn = get_db(str(DB_PATH))
    conn.execute(
        "UPDATE videos SET status='failed', error_message='some error' WHERE id=?",
        (video_id,),
    )
    conn.execute(
        "INSERT INTO asr_sentences (video_id, paragraph_id, sentence_index, "
        "start_time, end_time, text) VALUES (?, NULL, 1, 0.0, 1.5, 'bad asr')",
        (video_id,),
    )
    cursor = conn.execute(
        "INSERT INTO corpus_paragraphs (video_id, paragraph_index, start_time, "
        "end_time, text) VALUES (?, 1, 0.0, 1.5, 'bad paragraph')",
        (video_id,),
    )
    para_id = cursor.lastrowid
    conn.execute(
        "UPDATE asr_sentences SET paragraph_id=? WHERE video_id=?",
        (para_id, video_id),
    )
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/reprocess/{video_id}")
    assert resp.status_code == 202, (
        f"Expected 202, got {resp.status_code}: {resp.text}"
    )


def test_reprocess_resets_status_to_pending(client, sample_mp4):
    """After reprocess, video status is 'pending' and error_message is NULL."""
    video_id = upload_video(client, sample_mp4, "reprocess_status_test.mp4")

    conn = get_db(str(DB_PATH))
    conn.execute(
        "UPDATE videos SET status='failed', error_message='ASR failed' WHERE id=?",
        (video_id,),
    )
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/reprocess/{video_id}")
    assert resp.status_code == 202

    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT status, error_message FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert row["status"] == "pending", (
        f"Expected 'pending', got '{row['status']}'"
    )
    assert row["error_message"] is None, (
        f"Expected NULL error_message, got '{row['error_message']}'"
    )


def test_reprocess_clears_asr_and_paragraphs(client, sample_mp4):
    """After reprocess, asr_sentences and corpus_paragraphs are cleared."""
    video_id = upload_video(client, sample_mp4, "reprocess_clear_test.mp4")
    mp4_path = _get_stored_mp4_path(video_id)

    _seed_done_video(video_id, mp4_path)
    # Now set to failed so reprocess is meaningful.
    conn = get_db(str(DB_PATH))
    conn.execute(
        "UPDATE videos SET status='failed', error_message='test error' WHERE id=?",
        (video_id,),
    )
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/reprocess/{video_id}")
    assert resp.status_code == 202

    conn = get_db(str(DB_PATH))
    a = conn.execute(
        "SELECT COUNT(*) AS cnt FROM asr_sentences WHERE video_id=?", (video_id,)
    ).fetchone()
    p = conn.execute(
        "SELECT COUNT(*) AS cnt FROM corpus_paragraphs WHERE video_id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert a["cnt"] == 0, f"asr_sentences should be 0, got {a['cnt']}"
    assert p["cnt"] == 0, f"corpus_paragraphs should be 0, got {p['cnt']}"


def test_reprocess_does_not_push_to_queue(client, sample_mp4):
    """Reprocess does NOT auto-push to queue — status stays 'pending' and the
    video is not picked up by the worker automatically (verified by checking
    that the queue is empty / status remains pending after a short wait).
    """
    video_id = upload_video(client, sample_mp4, "reprocess_noqueue_test.mp4")

    conn = get_db(str(DB_PATH))
    conn.execute(
        "UPDATE videos SET status='failed', error_message='test' WHERE id=?",
        (video_id,),
    )
    conn.commit()
    conn.close()

    # Clear any pending items that might be in the queue from startup.
    import main
    while not main._task_queue.empty():
        try:
            main._task_queue.get_nowait()
        except:
            break

    resp = client.post(f"/api/corpus/reprocess/{video_id}")
    assert resp.status_code == 202

    # Status should be 'pending' immediately.
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT status FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert row["status"] == "pending"

    # The queue should not have received this video_id.
    # Wait a short amount and verify status is still 'pending'.
    time.sleep(0.5)
    conn = get_db(str(DB_PATH))
    row2 = conn.execute(
        "SELECT status FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert row2["status"] == "pending", (
        "Status should remain 'pending' (not auto-queued)"
    )


def test_reprocess_nonexistent_video_returns_404(client):
    """POST /api/corpus/reprocess/{video_id} returns 404 for unknown video_id."""
    resp = client.post("/api/corpus/reprocess/99999")
    assert resp.status_code == 404, (
        f"Expected 404, got {resp.status_code}: {resp.text}"
    )
