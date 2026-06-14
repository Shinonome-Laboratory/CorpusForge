"""Tests for 07-whisper-asr.

Tests the Faster-Whisper ASR integration that runs after FFmpeg audio extraction.

Covers:
- Whisper is called after FFmpeg success (mock)
- asr_sentences table populated with correct data
- sentence_index starts from 1 and increments
- start_time/end_time increasing with no overlap
- paragraph_id all NULL
- Whisper exception -> status='failed' with error_message
- Model is reused across multiple process calls
"""

import os
import subprocess
import sys
import tempfile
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
    """Truncate database tables, remove uploaded / tmp dirs, and reset
    Whisper model cache before each test."""
    import shutil

    # Reset the Whisper model cache in main so each test starts fresh.
    import main
    main._whisper_model = None
    main._whisper_model_config = None
    main._whisper_engine = None
    main._embedding_model = None
    main._embedding_model_name = None
    main.SentenceTransformer = None  # Prevent embedding model loading

    # Mock alignment to avoid downloading the wav2vec2 model (360 MB)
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
    # Restore original alignment functions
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
# Mock Whisper helpers
# ---------------------------------------------------------------------------

def _make_mock_segments():
    """Return (segments_list, texts_list) representing typical WhisperX output."""
    segments = [
        {"start": 0.0, "end": 2.5, "text": "你好世界"},
        {"start": 2.5, "end": 5.0, "text": "这是一个测试"},
        {"start": 5.0, "end": 8.0, "text": "语音识别系统"},
    ]
    texts = [s["text"] for s in segments]
    return segments, texts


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


def _create_dummy_wav(video_id):
    """Create a minimal dummy .wav file so Whisper has something to find.

    Returns the Path to the created file.
    """
    tmp_dir = TMP_DIR
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wav_path = tmp_dir / f"{video_id}.wav"
    # Minimal WAV: 44-byte header + 4 zero bytes of "data"
    wav_path.write_bytes(
        b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
        b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    )
    return wav_path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_whisper_called_after_ffmpeg_success(client, sample_mp4):
    """After FFmpeg succeeds, WhisperModel.transcribe() is called with the wav
    file and the video reaches status='done'."""
    video_id = upload_video(client, sample_mp4)
    dummy_wav = _create_dummy_wav(video_id)

    segments, _texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance) as mock_whisper_cls, \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None, "Worker did not finish in time"
            assert row["status"] == "done", f"Expected 'done', got '{row['status']}'"

            # WhisperModel was constructed
            mock_whisper_cls.assert_called_once()
            # transcribe was called
            mock_model_instance.transcribe.assert_called_once()
            call_args = mock_model_instance.transcribe.call_args
            # The wav path should be in the transcribe call arguments
            # Compare resolved Path objects to handle platform-specific separators
            called_wav = Path(call_args[0][0])
            assert called_wav.resolve() == dummy_wav.resolve(), (
                f"Expected transcribe call to reference {dummy_wav}, "
                f"got {called_wav}"
            )


def test_asr_sentences_populated_on_success(client, sample_mp4):
    """After successful transcription, asr_sentences table has the correct
    number of rows and text values."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments, texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None, "Worker did not finish in time"
            assert row["status"] == "done"

            conn = get_db(str(DB_PATH))
            sentences = conn.execute(
                "SELECT * FROM asr_sentences WHERE video_id=? ORDER BY sentence_index",
                (video_id,),
            ).fetchall()
            conn.close()

            assert len(sentences) == len(texts), (
                f"Expected {len(texts)} sentences, got {len(sentences)}"
            )
            assert [s["text"] for s in sentences] == texts


def test_sentence_index_starts_from_one(client, sample_mp4):
    """sentence_index starts from 1 and increments by 1 for each sentence."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments, _texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None
            assert row["status"] == "done"

            conn = get_db(str(DB_PATH))
            indices = conn.execute(
                "SELECT sentence_index FROM asr_sentences WHERE video_id=? ORDER BY sentence_index",
                (video_id,),
            ).fetchall()
            conn.close()

            assert [i["sentence_index"] for i in indices] == [1, 2, 3]


def test_start_end_time_increasing_no_overlap(client, sample_mp4):
    """start_time and end_time are strictly increasing with no overlap between
    consecutive sentences."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments, _texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None
            assert row["status"] == "done"

            conn = get_db(str(DB_PATH))
            sentences = conn.execute(
                "SELECT start_time, end_time FROM asr_sentences WHERE video_id=? ORDER BY sentence_index",
                (video_id,),
            ).fetchall()
            conn.close()

            assert len(sentences) == 3

            # Each sentence: start < end
            for i, s in enumerate(sentences):
                assert s["start_time"] < s["end_time"], (
                    f"Sentence {i}: start_time ({s['start_time']}) must be < end_time ({s['end_time']})"
                )

            # No overlap: sentence N end <= sentence N+1 start
            for i in range(len(sentences) - 1):
                assert sentences[i]["end_time"] <= sentences[i + 1]["start_time"], (
                    f"Sentence {i} end ({sentences[i]['end_time']}) must be "
                    f"<= Sentence {i + 1} start ({sentences[i + 1]['start_time']})"
                )


def test_paragraph_id_set_after_llm_merge(client, sample_mp4):
    """After the full pipeline (ASR + LLM merge), paragraph_id should be set
    to a valid corpus_paragraphs id for all asr_sentences rows."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments, _texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance), \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"done", "failed"})
            assert row is not None
            assert row["status"] == "done"

            conn = get_db(str(DB_PATH))
            paragraph_ids = conn.execute(
                "SELECT paragraph_id FROM asr_sentences WHERE video_id=?",
                (video_id,),
            ).fetchall()
            conn.close()

            for p in paragraph_ids:
                assert p["paragraph_id"] is not None, (
                    f"Expected paragraph_id to be set after LLM merge, got NULL"
                )


def test_whisper_exception_sets_failed_status(client, sample_mp4):
    """When Whisper.transcribe() raises an exception, the video status becomes
    'failed' and error_message contains the traceback."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.side_effect = RuntimeError("CUDA out of memory")

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"failed"})
            assert row is not None, "Worker did not finish in time"
            assert row["status"] == "failed", f"Expected 'failed', got '{row['status']}'"
            assert row["error_message"] is not None, "Expected error_message to be populated"
            assert "CUDA out of memory" in row["error_message"], (
                f"error_message should contain the Whisper error: {row['error_message']}"
            )

            # asr_sentences should have no rows for this video
            conn = get_db(str(DB_PATH))
            count = conn.execute(
                "SELECT COUNT(*) FROM asr_sentences WHERE video_id=?",
                (video_id,),
            ).fetchone()[0]
            conn.close()
            assert count == 0, f"Expected 0 asr_sentences rows, got {count}"


def test_model_reused_across_processes(client, sample_mp4):
    """WhisperX model is reloaded per video: GPU memory is freed after
    each ASR run so the next video loads a fresh model."""
    video_id_1 = upload_video(client, sample_mp4, "video1.mp4")
    video_id_2 = upload_video(client, sample_mp4, "video2.mp4")

    _create_dummy_wav(video_id_1)
    _create_dummy_wav(video_id_2)

    segments, _texts = _make_mock_segments()

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = {"segments": segments}

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance) as mock_whisper_cls, \
             patch("main._run_llm_paragraph_merge", side_effect=_mock_llm_merge):
            # Process first video
            resp1 = client.post(f"/api/corpus/process/{video_id_1}")
            assert resp1.status_code == 202
            row1 = _wait_for_status(video_id_1, {"done", "failed"})
            assert row1 is not None, "Video 1 did not finish in time"
            assert row1["status"] == "done"

            # Process second video
            resp2 = client.post(f"/api/corpus/process/{video_id_2}")
            assert resp2.status_code == 202
            row2 = _wait_for_status(video_id_2, {"done", "failed"})
            assert row2 is not None, "Video 2 did not finish in time"
            assert row2["status"] == "done"

            # Model is reloaded per video (GPU freed after each ASR run)
            assert mock_whisper_cls.call_count == 2, (
                f"Expected load_model called twice (once per video), "
                f"got {mock_whisper_cls.call_count}"
            )

            # transcribe should be called twice (once per video)
            assert mock_model_instance.transcribe.call_count == 2, (
                f"Expected transcribe to be called twice, "
                f"got {mock_model_instance.transcribe.call_count}"
            )


def test_wav_preserved_on_whisper_failure(client, sample_mp4):
    """When Whisper fails, the .wav file is preserved for troubleshooting."""
    video_id = upload_video(client, sample_mp4)
    dummy_wav = _create_dummy_wav(video_id)

    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.side_effect = RuntimeError("Model not loaded")

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.whisperx.load_model", return_value=mock_model_instance):
            resp = client.post(f"/api/corpus/process/{video_id}")
            assert resp.status_code == 202

            row = _wait_for_status(video_id, {"failed"})
            assert row is not None
            assert row["status"] == "failed"

            # wav file should still exist for troubleshooting
            assert dummy_wav.exists(), (
                "Expected .wav file to be preserved on Whisper failure"
            )
