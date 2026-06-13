"""Tests for 08-llm-paragraph-merge.

Tests the Ollama LLM paragraph semantic merge that runs after Whisper ASR.

Covers:
- LLM is called after ASR success (mock Ollama API)
- corpus_paragraphs table populated with correct data
- Paragraph text/start_time/end_time match asr_sentences
- paragraph_id correctly backfilled to asr_sentences
- LLM bad response -> status='failed' (mock bad response)
- Transaction protection: no partial data on failure
- Final status='done' after successful pipeline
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

DB_PATH = PROJECT_ROOT / "corpus.db"
STORAGE_DIR = PROJECT_ROOT / "videos"
TMP_DIR = PROJECT_ROOT / "tmp"


def _truncate_all_tables():
    """Delete all rows from every table without removing the DB file.

    Deletion order respects FK constraints: children first, then parents.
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
    """Truncate database tables, remove uploaded / tmp dirs, and reset caches."""
    import shutil

    # Reset caches so each test starts fresh.
    import main
    main._whisper_model = None
    main._whisper_model_config = None

    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if TMP_DIR.exists():
        shutil.rmtree(str(TMP_DIR))
    yield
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
# Mock helpers
# ---------------------------------------------------------------------------

class MockSegment:
    """Simulates a faster-whisper segment object with .start, .end, .text."""

    def __init__(self, start, end, text):
        self.start = start
        self.end = end
        self.text = text


def _make_mock_segments():
    """Return 5 mock segments covering a typical short transcription."""
    return [
        MockSegment(0.0, 1.0, "你好"),
        MockSegment(1.0, 2.0, "世界"),
        MockSegment(2.0, 3.5, "这是"),
        MockSegment(3.5, 5.0, "测试内容"),
        MockSegment(5.0, 7.0, "再见"),
    ]


def _make_llm_response_json():
    """Return the expected LLM paragraph merge JSON string.

    Merges 5 sentences into 3 paragraphs:
      Paragraph 1: sentences [1, 2] -> "你好世界"
      Paragraph 2: sentences [3, 4] -> "这是测试内容"
      Paragraph 3: sentence  [5]    -> "再见"
    """
    import json
    groups = [
        {"paragraph_index": 1, "sentence_indices": [1, 2]},
        {"paragraph_index": 2, "sentence_indices": [3, 4]},
        {"paragraph_index": 3, "sentence_indices": [5]},
    ]
    return json.dumps(groups, ensure_ascii=False)


def _make_mock_httpx_response(content_json_str, status_code=200):
    """Build a mock httpx response that mimics Ollama's /api/chat format."""
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.json.return_value = {
        "model": "qwen2.5:14b-instruct",
        "message": {
            "role": "assistant",
            "content": content_json_str,
        },
    }
    return mock_resp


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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_llm_called_after_asr_success(client, sample_mp4):
    """After Whisper ASR succeeds, the Ollama API is called and the pipeline
    completes with status='done'."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    mock_httpx_resp = _make_mock_httpx_response(_make_llm_response_json())

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"done", "failed"})
                assert row is not None, "Worker did not finish in time"
                assert row["status"] == "done", (
                    f"Expected 'done', got '{row['status']}'"
                )

                # LLM API was called
                mock_client_instance.post.assert_called_once()
                call_args = mock_client_instance.post.call_args
                # Verify the URL includes /api/chat
                assert call_args is not None
                url = call_args[0][0] if call_args[0] else ""
                assert "/api/chat" in url, f"Expected /api/chat in URL, got '{url}'"


def test_paragraphs_inserted_on_success(client, sample_mp4):
    """After successful LLM merge, corpus_paragraphs has the correct number of
    paragraphs with expected text."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    mock_httpx_resp = _make_mock_httpx_response(_make_llm_response_json())

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"done", "failed"})
                assert row is not None
                assert row["status"] == "done"

                conn = get_db(str(DB_PATH))
                paragraphs = conn.execute(
                    """SELECT paragraph_index, start_time, end_time, text
                       FROM corpus_paragraphs
                       WHERE video_id=?
                       ORDER BY paragraph_index""",
                    (video_id,),
                ).fetchall()
                conn.close()

                assert len(paragraphs) == 3, (
                    f"Expected 3 paragraphs, got {len(paragraphs)}"
                )
                # Verify paragraph texts
                assert paragraphs[0]["text"] == "你好世界"
                assert paragraphs[1]["text"] == "这是测试内容"
                assert paragraphs[2]["text"] == "再见"


def test_paragraph_time_bounds_match_sentences(client, sample_mp4):
    """Each paragraph's start_time and end_time match the first and last
    sentence in the group."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    mock_httpx_resp = _make_mock_httpx_response(_make_llm_response_json())

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"done"})
                assert row is not None and row["status"] == "done"

                conn = get_db(str(DB_PATH))
                paragraphs = conn.execute(
                    """SELECT paragraph_index, start_time, end_time
                       FROM corpus_paragraphs
                       WHERE video_id=?
                       ORDER BY paragraph_index""",
                    (video_id,),
                ).fetchall()
                conn.close()

                # Paragraph 1: sentences [1, 2] -> start=0.0, end=2.0
                assert paragraphs[0]["start_time"] == 0.0
                assert paragraphs[0]["end_time"] == 2.0
                # Paragraph 2: sentences [3, 4] -> start=2.0, end=5.0
                assert paragraphs[1]["start_time"] == 2.0
                assert paragraphs[1]["end_time"] == 5.0
                # Paragraph 3: sentence [5] -> start=5.0, end=7.0
                assert paragraphs[2]["start_time"] == 5.0
                assert paragraphs[2]["end_time"] == 7.0


def test_paragraph_id_backfilled_to_sentences(client, sample_mp4):
    """After LLM merge, each asr_sentence has its paragraph_id set to the
    correct corpus_paragraphs row."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    mock_httpx_resp = _make_mock_httpx_response(_make_llm_response_json())

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"done"})
                assert row is not None and row["status"] == "done"

                conn = get_db(str(DB_PATH))

                # Get paragraph IDs
                paragraphs = conn.execute(
                    """SELECT id, paragraph_index FROM corpus_paragraphs
                       WHERE video_id=? ORDER BY paragraph_index""",
                    (video_id,),
                ).fetchall()
                para_id_by_index = {p["paragraph_index"]: p["id"] for p in paragraphs}

                # Check sentences
                sentences = conn.execute(
                    """SELECT sentence_index, paragraph_id
                       FROM asr_sentences
                       WHERE video_id=?
                       ORDER BY sentence_index""",
                    (video_id,),
                ).fetchall()
                conn.close()

                # Sentence 1, 2 -> paragraph 1
                assert sentences[0]["paragraph_id"] == para_id_by_index[1]
                assert sentences[1]["paragraph_id"] == para_id_by_index[1]
                # Sentence 3, 4 -> paragraph 2
                assert sentences[2]["paragraph_id"] == para_id_by_index[2]
                assert sentences[3]["paragraph_id"] == para_id_by_index[2]
                # Sentence 5 -> paragraph 3
                assert sentences[4]["paragraph_id"] == para_id_by_index[3]


def test_llm_bad_response_sets_failed_status(client, sample_mp4):
    """When LLM returns malformed JSON, status='failed' and error_message is set."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    # Bad response: not valid JSON
    mock_httpx_resp = _make_mock_httpx_response("this is not json at all")

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"failed"})
                assert row is not None, "Worker did not finish in time"
                assert row["status"] == "failed", (
                    f"Expected 'failed', got '{row['status']}'"
                )
                assert row["error_message"] is not None, (
                    "Expected error_message to be populated"
                )


def test_llm_extra_sentence_indices_sets_failed(client, sample_mp4):
    """When LLM returns sentence_indices beyond the valid range, status='failed'."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()  # 5 sentences
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    # Bad response: references sentence_index 99 (out of range)
    import json
    bad_groups = [
        {"paragraph_index": 1, "sentence_indices": [1, 2]},
        {"paragraph_index": 2, "sentence_indices": [3, 99]},  # 99 out of range
    ]
    mock_httpx_resp = _make_mock_httpx_response(
        json.dumps(bad_groups, ensure_ascii=False)
    )

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"failed"})
                assert row is not None
                assert row["status"] == "failed"


def test_llm_missing_sentence_indices_sets_failed(client, sample_mp4):
    """When LLM returns groups that miss some sentences, status='failed'."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()  # 5 sentences
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    # Bad response: only covers sentences 1-3, misses 4-5
    import json
    bad_groups = [
        {"paragraph_index": 1, "sentence_indices": [1, 2, 3]},
        # Missing sentence_indices 4, 5
    ]
    mock_httpx_resp = _make_mock_httpx_response(
        json.dumps(bad_groups, ensure_ascii=False)
    )

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"failed"})
                assert row is not None
                assert row["status"] == "failed"


def test_no_partial_data_on_llm_failure(client, sample_mp4):
    """Transaction protection: when LLM response validation fails after partial
    inserts would have occurred, no data remains in corpus_paragraphs and
    asr_sentences.paragraph_id remains NULL."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    # Bad response: duplicate sentence_index
    import json
    bad_groups = [
        {"paragraph_index": 1, "sentence_indices": [1, 2, 3]},
        {"paragraph_index": 2, "sentence_indices": [3, 4, 5]},  # 3 duplicated
    ]
    mock_httpx_resp = _make_mock_httpx_response(
        json.dumps(bad_groups, ensure_ascii=False)
    )

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"failed"})
                assert row is not None
                assert row["status"] == "failed"

                conn = get_db(str(DB_PATH))
                # No paragraphs should exist for this video
                para_count = conn.execute(
                    "SELECT COUNT(*) FROM corpus_paragraphs WHERE video_id=?",
                    (video_id,),
                ).fetchone()[0]
                # asr_sentences should still exist (from the successful ASR step)
                sent_count = conn.execute(
                    "SELECT COUNT(*) FROM asr_sentences WHERE video_id=?",
                    (video_id,),
                ).fetchone()[0]
                conn.close()

                assert para_count == 0, (
                    f"Expected 0 paragraphs on failure, got {para_count}"
                )
                # ASR sentences should have been preserved (not rolled back,
                # because the ASR transaction was separately committed)
                assert sent_count == 5, (
                    f"Expected 5 asr_sentences from ASR step, got {sent_count}"
                )
                # But their paragraph_id should still be NULL
                conn2 = get_db(str(DB_PATH))
                all_null = conn2.execute(
                    """SELECT COUNT(*) FROM asr_sentences
                       WHERE video_id=? AND paragraph_id IS NOT NULL""",
                    (video_id,),
                ).fetchone()[0]
                conn2.close()
                assert all_null == 0, (
                    f"Expected all paragraph_id=NULL, got {all_null} non-null"
                )


def test_llm_http_error_sets_failed(client, sample_mp4):
    """When Ollama API returns a non-200 status, status='failed'."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    # HTTP 500 error from Ollama
    mock_httpx_resp = MagicMock()
    mock_httpx_resp.status_code = 500
    mock_httpx_resp.text = "Internal Server Error"

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"failed"})
                assert row is not None
                assert row["status"] == "failed"
                assert row["error_message"] is not None


def test_final_status_is_done_after_full_pipeline(client, sample_mp4):
    """The complete pipeline (FFmpeg -> ASR -> LLM) ends with status='done'
    and error_message=NULL."""
    video_id = upload_video(client, sample_mp4)
    _create_dummy_wav(video_id)

    segments = _make_mock_segments()
    mock_model_instance = MagicMock()
    mock_model_instance.transcribe.return_value = (segments, None)

    mock_httpx_resp = _make_mock_httpx_response(_make_llm_response_json())

    with patch("subprocess.run") as mock_ffmpeg:
        mock_ffmpeg.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch("main.WhisperModel", return_value=mock_model_instance):
            with patch("httpx.Client") as mock_httpx_client_cls:
                mock_client_instance = MagicMock()
                mock_client_instance.__enter__.return_value = mock_client_instance
                mock_client_instance.__exit__.return_value = False
                mock_client_instance.post.return_value = mock_httpx_resp
                mock_httpx_client_cls.return_value = mock_client_instance

                resp = client.post(f"/api/corpus/process/{video_id}")
                assert resp.status_code == 202

                row = _wait_for_status(video_id, {"done", "failed"})
                assert row is not None, "Worker did not finish in time"
                assert row["status"] == "done"
                assert row["error_message"] is None, (
                    f"Expected error_message=NULL, got '{row['error_message']}'"
                )
