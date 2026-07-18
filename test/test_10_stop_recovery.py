"""Tests for 10-stop-and-recovery.

Tests the POST /api/corpus/stop/{video_id} endpoint and server-startup
queue recovery.

Covers:
- POST /api/corpus/stop/{video_id} returns 200 for a processing video
- After stop, status reverts to 'pending'
- After stop, asr_sentences are cleared
- stop on non-processing video returns 400
- Server restart auto-queues pending videos
- Completed (done) videos are unaffected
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


def _make_mock_segments():
    """Return mock segments in WhisperX format."""
    return [
        {"start": 0.0, "end": 1.5, "text": "test sentence one"},
        {"start": 1.5, "end": 3.0, "text": "test sentence two"},
    ]


def _create_dummy_wav(video_id):
    tmp_dir = TMP_DIR
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wav_path = tmp_dir / f"{video_id}.wav"
    wav_path.write_bytes(
        b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
        b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    )
    return wav_path


def _mock_llm_merge(conn, video_id):
    """Mock _run_llm_paragraph_merge: set status='done' in a transaction."""
    conn.execute("BEGIN")
    conn.execute(
        "UPDATE videos SET status='done', error_message=NULL WHERE id=?",
        (video_id,),
    )
    sentences = conn.execute(
        "SELECT sentence_index FROM asr_sentences WHERE video_id=? ORDER BY sentence_index",
        (video_id,),
    ).fetchall()
    if sentences:
        cursor = conn.execute(
            """INSERT INTO corpus_paragraphs
               (video_id, paragraph_index, start_time, end_time, text)
               VALUES (?, 1, 0.0, 1.0, 'mock text')""",
            (video_id,),
        )
        para_id = cursor.lastrowid
        for s in sentences:
            conn.execute(
                "UPDATE asr_sentences SET paragraph_id=? WHERE video_id=? AND sentence_index=?",
                (para_id, video_id, s["sentence_index"]),
            )
    conn.execute("COMMIT")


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

    # Mock alignment to avoid downloading wav2vec2 (360 MB)
    _orig_align = getattr(main.whisperx, "load_align_model", None)
    _orig_align_fn = getattr(main.whisperx, "align", None)
    if main.whisperx is not None:
        main.whisperx.load_align_model = MagicMock()
        def _passthrough_align(segments, *args, **kwargs):
            return {"segments": segments}
        main.whisperx.align = _passthrough_align
    yield
    if main.whisperx is not None:
        if _orig_align is not None:
            main.whisperx.load_align_model = _orig_align
        if _orig_align_fn is not None:
            main.whisperx.align = _orig_align_fn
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


def _wait_for_status(video_id, statuses, timeout=5.0):
    """Poll the DB until the video reaches one of the given statuses."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        conn = get_db(str(DB_PATH))
        row = conn.execute(
            "SELECT status, error_message FROM videos WHERE id=?", (video_id,)
        ).fetchone()
        conn.close()
        if row and row["status"] in statuses:
            return row
        time.sleep(0.1)
    return None


# ---------------------------------------------------------------------------
# Tests: stop endpoint
# ---------------------------------------------------------------------------


def test_stop_returns_200_for_processing_video(client, sample_mp4):
    """POST /api/corpus/stop/{video_id} returns 200 for a processing video."""
    video_id = upload_video(client, sample_mp4)

    # Hold the worker inside FFmpeg so the video stays 'processing'.
    ffmpeg_started = threading.Event()
    ffmpeg_continue = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_started.set()
            ffmpeg_continue.wait(timeout=10)
            return MagicMock(returncode=0, stdout="", stderr="")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        resp = client.post(f"/api/corpus/process/{video_id}")
        assert resp.status_code == 202

        # Wait for the worker to start processing.
        assert ffmpeg_started.wait(timeout=5), "Worker did not start FFmpeg in time"

        # Now call stop while processing.
        stop_resp = client.post(f"/api/corpus/stop/{video_id}")
        assert stop_resp.status_code == 200, (
            f"Expected 200, got {stop_resp.status_code}: {stop_resp.text}"
        )

        # Let the worker finish so cleanup can proceed.
        ffmpeg_continue.set()

    # Wait for worker to finish and observe cancel.
    time.sleep(0.5)


def test_stop_resets_status_to_pending(client, sample_mp4):
    """After stop, the video status is reset to 'pending'."""
    video_id = upload_video(client, sample_mp4)

    ffmpeg_started = threading.Event()
    ffmpeg_continue = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_started.set()
            ffmpeg_continue.wait(timeout=10)
            return MagicMock(returncode=0, stdout="", stderr="")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        client.post(f"/api/corpus/process/{video_id}")
        assert ffmpeg_started.wait(timeout=5)

        # Verify status is 'processing' before stop.
        conn = get_db(str(DB_PATH))
        row = conn.execute(
            "SELECT status FROM videos WHERE id=?", (video_id,)
        ).fetchone()
        conn.close()
        assert row["status"] == "processing", (
            f"Expected 'processing', got '{row['status']}'"
        )

        # Call stop.
        stop_resp = client.post(f"/api/corpus/stop/{video_id}")
        assert stop_resp.status_code == 200

        # After stop, status should be 'pending'.
        conn = get_db(str(DB_PATH))
        row = conn.execute(
            "SELECT status FROM videos WHERE id=?", (video_id,)
        ).fetchone()
        conn.close()
        assert row["status"] == "pending", (
            f"Expected 'pending' after stop, got '{row['status']}'"
        )

        ffmpeg_continue.set()

    time.sleep(0.5)


def test_stop_clears_asr_sentences(client, sample_mp4):
    """After stop, asr_sentences for the video are cleared."""
    video_id = upload_video(client, sample_mp4)

    ffmpeg_started = threading.Event()
    ffmpeg_continue = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_started.set()
            ffmpeg_continue.wait(timeout=10)
            return MagicMock(returncode=0, stdout="", stderr="")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        client.post(f"/api/corpus/process/{video_id}")
        assert ffmpeg_started.wait(timeout=5)

        # Call stop.
        stop_resp = client.post(f"/api/corpus/stop/{video_id}")
        assert stop_resp.status_code == 200

        # asr_sentences should be cleared.
        conn = get_db(str(DB_PATH))
        rows = conn.execute(
            "SELECT COUNT(*) AS cnt FROM asr_sentences WHERE video_id=?",
            (video_id,),
        ).fetchone()
        conn.close()
        assert rows["cnt"] == 0, (
            f"Expected 0 asr_sentences after stop, got {rows['cnt']}"
        )

        ffmpeg_continue.set()

    time.sleep(0.5)


def test_stop_returns_400_for_non_processing(client, sample_mp4):
    """POST /api/corpus/stop/{video_id} returns 400 when video is not processing."""
    video_id = upload_video(client, sample_mp4)

    # Video is 'pending' — stop should return 400.
    resp = client.post(f"/api/corpus/stop/{video_id}")
    assert resp.status_code == 400, (
        f"Expected 400 for pending video, got {resp.status_code}"
    )
    assert "not currently processing" in resp.json()["detail"].lower()

    # Set status to 'done' — stop should return 400.
    conn = get_db(str(DB_PATH))
    conn.execute("UPDATE videos SET status='done' WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/stop/{video_id}")
    assert resp.status_code == 400, (
        f"Expected 400 for done video, got {resp.status_code}"
    )

    # Set status to 'failed' — stop should return 400.
    conn = get_db(str(DB_PATH))
    conn.execute("UPDATE videos SET status='failed' WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/stop/{video_id}")
    assert resp.status_code == 400, (
        f"Expected 400 for failed video, got {resp.status_code}"
    )


def test_stop_returns_404_for_nonexistent_video(client):
    """POST /api/corpus/stop/{video_id} returns 404 for unknown video_id."""
    resp = client.post("/api/corpus/stop/99999")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"


# ---------------------------------------------------------------------------
# Tests: startup recovery
# ---------------------------------------------------------------------------


def test_startup_does_not_auto_queue_pending_videos(client, sample_mp4):
    """Startup recovery is deliberately DISABLED — pending videos stay pending.

    Auto-queueing on boot was removed on purpose (PRD §8): restarting the
    server must never kick off long GPU jobs behind the user's back.  A
    pending video is only processed when the user explicitly presses start.

    Simulates a restart by opening a fresh TestClient, which fires the
    lifespan startup event again.
    """
    video_id = upload_video(client, sample_mp4, "recovery_test.mp4")
    _create_dummy_wav(video_id)

    conn = get_db(str(DB_PATH))
    conn.execute("UPDATE videos SET status='pending' WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    from fastapi.testclient import TestClient

    from main import app

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            with TestClient(app):
                # Give a worker that *would* pick it up ample time to do so.
                moved = _wait_for_status(
                    video_id, {"processing", "done", "failed"}, timeout=3.0
                )
                assert moved is None, (
                    "Startup must NOT auto-queue pending videos, but the "
                    f"video moved to '{moved['status'] if moved else '?'}'"
                )

    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT status FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()
    assert row["status"] == "pending", (
        f"Expected the video to stay 'pending', got '{row['status']}'"
    )


def test_pending_video_still_processes_when_user_starts_it(client, sample_mp4):
    """The flip side of the above: an explicit start request DOES process it.

    Guards against 'fixing' the no-auto-queue rule by breaking the queue.
    """
    video_id = upload_video(client, sample_mp4, "manual_start.mp4")
    _create_dummy_wav(video_id)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done"})
            assert row is not None and row["status"] == "done"


def test_completed_videos_not_affected_by_recovery(client, sample_mp4):
    """Videos with status='done' are NOT re-queued on startup recovery."""
    # Upload and fully process a video to completion.
    video_id_done = upload_video(client, sample_mp4, "done_video.mp4")
    _create_dummy_wav(video_id_done)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            client.post(f"/api/corpus/process/{video_id_done}")

            row = _wait_for_status(video_id_done, {"done"})
            assert row is not None, "Video should reach 'done' status"
            assert row["status"] == "done"

    # Record the completion time / status before "restart".
    conn = get_db(str(DB_PATH))
    before = conn.execute(
        "SELECT status FROM videos WHERE id=?", (video_id_done,)
    ).fetchone()
    conn.close()
    assert before["status"] == "done"

    # Simulate restart with a new TestClient.
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as tc2:
        # The done video should still be 'done'.
        conn = get_db(str(DB_PATH))
        after = conn.execute(
            "SELECT status FROM videos WHERE id=?", (video_id_done,)
        ).fetchone()
        conn.close()
        assert after["status"] == "done", (
            f"Done video should remain 'done', got '{after['status']}'"
        )

        # Trying to stop a done video still returns 400.
        resp = tc2.post(f"/api/corpus/stop/{video_id_done}")
        assert resp.status_code == 400


def test_stop_returns_404_for_nonexistent_video(client):
    """POST /api/corpus/stop/{video_id} returns 404 for unknown video_id."""
    resp = client.post("/api/corpus/stop/99999")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
