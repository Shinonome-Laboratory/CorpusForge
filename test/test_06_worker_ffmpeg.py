"""Tests for 06-worker-ffmpeg.

Tests the POST /api/corpus/process/{video_id} endpoint and the background
Worker + FFmpeg audio extraction pipeline.

Covers:
- POST /api/corpus/process/{video_id} returns 202 for pending/failed videos
- Rejects videos with other statuses (400)
- status 流转 pending → processing 可观测
- FFmpeg 成功生成 .wav 文件
- FFmpeg 失败时 status='failed'，error_message 有内容
- 队列串行处理：第二个视频等待第一个完成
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
    """Return a short list of mock segments for pipeline tests (WhisperX format)."""
    return [
        {"start": 0.0, "end": 1.5, "text": "test sentence one"},
        {"start": 1.5, "end": 3.0, "text": "test sentence two"},
    ]


def _mock_llm_merge(conn, video_id):
    """Mock _run_llm_paragraph_merge: set status='done' in a transaction."""
    conn.execute("BEGIN")
    conn.execute(
        "UPDATE videos SET status='done', error_message=NULL WHERE id=?",
        (video_id,),
    )
    # Simulate inserting one paragraph and backfilling sentence ids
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


def _create_dummy_wav(video_id):
    """Create a minimal .wav file so the ASR step can find something."""
    tmp_dir = TMP_DIR
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wav_path = tmp_dir / f"{video_id}.wav"
    wav_path.write_bytes(
        b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
        b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    )
    return wav_path


def _truncate_all_tables():
    """Delete all rows from every table without removing the DB file.

    This avoids file-lock conflicts with the background worker thread.
    """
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

    # Reset Whisper globals so caching from one test never leaks to another.
    import main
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

    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if TMP_DIR.exists():
        shutil.rmtree(str(TMP_DIR))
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
    """Poll the DB until the video reaches one of the given statuses.

    Returns the row (sqlite3.Row) on match, or None on timeout.
    """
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
# Tests
# ---------------------------------------------------------------------------


def test_process_returns_202_for_pending_video(client, sample_mp4):
    """POST /api/corpus/process/{video_id} returns 202 for a pending video."""
    video_id = upload_video(client, sample_mp4)

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        resp = client.post(f"/api/corpus/process/{video_id}")

    assert resp.status_code == 202, f"Expected 202, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["video_id"] == video_id

    # Wait for worker to finish so the next test's cleanup sees a closed DB
    _wait_for_status(video_id, {"done", "failed"})


def test_process_returns_202_for_failed_video(client, sample_mp4):
    """POST /api/corpus/process/{video_id} returns 202 for a failed video (retry)."""
    video_id = upload_video(client, sample_mp4)

    # Manually set status to 'failed'
    conn = get_db(str(DB_PATH))
    conn.execute("UPDATE videos SET status='failed' WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        resp = client.post(f"/api/corpus/process/{video_id}")

    assert resp.status_code == 202, f"Expected 202, got {resp.status_code}: {resp.text}"
    _wait_for_status(video_id, {"done", "failed"})


def test_process_rejects_non_pending_or_failed(client, sample_mp4):
    """POST /api/corpus/process/{video_id} returns 400 for non-pending/failed video."""
    video_id = upload_video(client, sample_mp4)

    # Manually set status to 'done'
    conn = get_db(str(DB_PATH))
    conn.execute("UPDATE videos SET status='done' WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    resp = client.post(f"/api/corpus/process/{video_id}")
    assert resp.status_code == 400, f"Expected 400, got {resp.status_code}"


def test_process_returns_404_for_nonexistent_video(client):
    """POST /api/corpus/process/{video_id} returns 404 for unknown video_id."""
    resp = client.post("/api/corpus/process/99999")
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"


def test_status_flows_pending_to_processing(client, sample_mp4):
    """After /process is called, the video status transitions from pending to
    processing (observable via direct DB query)."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    # Use an Event to hold the worker inside the FFmpeg call so we can observe
    # the intermediate 'processing' state.
    ffmpeg_started = threading.Event()
    ffmpeg_continue = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        # Only intercept calls that look like ffmpeg audio extraction
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_started.set()
            ffmpeg_continue.wait(timeout=10)
            return MagicMock(returncode=0, stdout="", stderr="")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            # Wait for the worker to pick up the task and start processing
            assert ffmpeg_started.wait(timeout=5), "Worker did not start FFmpeg in time"

            # Now check DB: status should be 'processing'
            conn = get_db(str(DB_PATH))
            row = conn.execute(
                "SELECT status FROM videos WHERE id=?", (video_id,)
            ).fetchone()
            conn.close()
            assert row is not None
            assert row["status"] == "processing", (
                f"Expected 'processing', got '{row['status']}'"
            )

            # Let the worker finish
            ffmpeg_continue.set()

            # After worker finishes, status should be 'done' (wait inside the
            # patch so the WhisperModel mock is still active)
            final = _wait_for_status(video_id, {"done"})
            assert final is not None, f"Expected status='done', timed out"


def test_ffmpeg_success_cleans_up_wav(client, sample_mp4):
    """After successful FFmpeg + Whisper processing, the .wav file is deleted
    and status is 'done'."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            # Wait for worker to finish (inside patches so mocks stay active)
            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None, "Worker did not finish in time"
            assert row["status"] == "done", f"Expected 'done', got '{row['status']}'"

    # Verify no .wav files remain in tmp/ for this video_id
    tmp_dir = TMP_DIR
    if tmp_dir.exists():
        wav_files = list(tmp_dir.glob(f"{video_id}*"))
        assert len(wav_files) == 0, f"Expected no .wav files, found: {wav_files}"


def test_ffmpeg_failure_sets_failed_status(client, sample_mp4):
    """When FFmpeg fails (non-zero return code), status='failed' and
    error_message is populated."""
    video_id = upload_video(client, sample_mp4)

    # Use events to keep the mock active until the worker finishes.
    ffmpeg_done = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_done.set()
            return MagicMock(
                returncode=1, stdout="", stderr="FFmpeg error: invalid codec"
            )
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        resp = client.post(f"/api/corpus/process/{video_id}")
        assert resp.status_code == 202

        # Wait for the worker to pick up the task and call (mocked) FFmpeg
        assert ffmpeg_done.wait(timeout=5), "Worker did not call FFmpeg in time"

        # Now wait for 'failed' status inside the mock context
        row = _wait_for_status(video_id, {"failed"})
        assert row is not None, "Worker did not finish in time"
        assert row["status"] == "failed", f"Expected 'failed', got '{row['status']}'"
        assert row["error_message"] is not None, "Expected error_message to be populated"
        assert "FFmpeg" in row["error_message"], (
            f"error_message should mention FFmpeg: {row['error_message']}"
        )


def test_ffmpeg_failure_preserves_wav_file(client, sample_mp4):
    """When FFmpeg fails, the .wav file is preserved for troubleshooting.

    We pre-create a dummy wav file, mock FFmpeg to fail, and verify the
    dummy wav still exists after the failure path completes.
    """
    video_id = upload_video(client, sample_mp4)

    tmp_dir = TMP_DIR
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dummy_wav = tmp_dir / f"{video_id}.wav"
    dummy_wav.write_bytes(b"dummy wav data")

    ffmpeg_done = threading.Event()
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            ffmpeg_done.set()
            return MagicMock(returncode=1, stdout="", stderr="Simulated FFmpeg crash")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        resp = client.post(f"/api/corpus/process/{video_id}")
        assert resp.status_code == 202

        # Wait for the worker to call (mocked) FFmpeg
        assert ffmpeg_done.wait(timeout=5), "Worker did not call FFmpeg in time"

        # Wait for 'failed' status inside the mock context
        row = _wait_for_status(video_id, {"failed"})
        assert row is not None, "Worker did not finish in time"

        # The dummy wav should still exist (it was not deleted on failure)
        assert dummy_wav.exists(), (
            "Expected .wav file to be preserved on FFmpeg failure for troubleshooting"
        )


def test_queue_serial_processing(client, sample_mp4):
    """Two videos submitted simultaneously: the second one waits for the first
    to complete before it starts processing."""
    video_id_1 = upload_video(client, sample_mp4, "video1.mp4")
    video_id_2 = upload_video(client, sample_mp4, "video2.mp4")

    _create_dummy_wav(video_id_1)
    _create_dummy_wav(video_id_2)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": _make_mock_segments()}

    # Use events to control when each FFmpeg call completes.
    v1_started = threading.Event()
    v1_continue = threading.Event()
    v2_started = threading.Event()
    v2_continue = threading.Event()

    call_count = [0]  # Use list for mutability in closure
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        cmd_str = " ".join(args) if isinstance(args, list) else str(args)
        if "ffmpeg" in cmd_str and "-ar" in cmd_str:
            call_count[0] += 1
            n = call_count[0]
            if n == 1:
                v1_started.set()
                v1_continue.wait(timeout=10)
                return MagicMock(returncode=0, stdout="", stderr="")
            else:
                v2_started.set()
                v2_continue.wait(timeout=10)
                return MagicMock(returncode=0, stdout="", stderr="")
        return original_run(args, **kwargs)

    with patch("subprocess.run", side_effect=mock_run):
        with patch("main.whisperx.load_model", return_value=mock_model), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            # Submit video 1
            resp1 = client.post(f"/api/corpus/process/{video_id_1}")
            assert resp1.status_code == 202

            # Wait for video 1 to start
            assert v1_started.wait(timeout=5), "Video 1 did not start processing"

            # Submit video 2 while video 1 is still processing
            resp2 = client.post(f"/api/corpus/process/{video_id_2}")
            assert resp2.status_code == 202

            # Small delay to let the queue settle
            time.sleep(0.3)

            # Video 2 should NOT have started yet (v2_started should be unset)
            assert not v2_started.is_set(), (
                "Video 2 should not start before Video 1 completes (serial processing)"
            )

            # Verify video 2 is still 'pending'
            conn = get_db(str(DB_PATH))
            row2 = conn.execute(
                "SELECT status FROM videos WHERE id=?", (video_id_2,)
            ).fetchone()
            conn.close()
            assert row2["status"] == "pending", (
                f"Video 2 should be 'pending' while Video 1 processes, got '{row2['status']}'"
            )

            # Let video 1 finish
            v1_continue.set()

            # Wait for video 2 to start processing
            assert v2_started.wait(timeout=5), "Video 2 did not start after Video 1 finished"

            # Let video 2 finish
            v2_continue.set()

            # Wait for both to finish inside the patches
            for vid, label in [(video_id_1, "Video 1"), (video_id_2, "Video 2")]:
                row = _wait_for_status(vid, {"done"})
                assert row is not None, f"{label} (id={vid}) should be 'done' after processing"

    # (Patches removed; both videos already confirmed done above)
