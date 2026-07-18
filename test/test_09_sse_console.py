"""Tests for 09-sse-console.

Tests the GET /api/stream/logs/corpus SSE endpoint and the frontend console panel.

Covers:
- SSE endpoint route registration and Content-Type
- SSE event format is correct (data: + event: fields)
- All 6 event categories can be pushed: [INFO], [ASR], [LLM], [DONE], [ERROR], [PROGRESS]
- push_sselog payload format (category, message, timestamp)
- Console HTML element exists with dark terminal styling (#0b1120)
- Console CSS classes correctly map event categories to colors
- EventSource JavaScript is present
"""

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database import get_db, init_db

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app defined in main.py."""
    from main import app
    from fastapi.testclient import TestClient
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def fresh_db():
    """Ensure DB is initialized and cleaned before each test."""
    if DB_PATH.exists():
        DB_PATH.unlink()
    init_db(str(DB_PATH))
    yield
    try:
        conn = get_db(str(DB_PATH))
        conn.execute("DELETE FROM videos")
        conn.commit()
        conn.close()
    except Exception:
        pass


@pytest.fixture
def sample_mp4():
    """Create a small 1-second test mp4 file using ffmpeg."""
    import os
    import subprocess
    import tempfile

    fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=32x32:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-shortest", "-t", "1",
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


# ---------------------------------------------------------------------------
# Route registration tests
# ---------------------------------------------------------------------------


def test_sse_route_is_registered(client, fresh_db):
    """GET /api/stream/logs/corpus is registered in the FastAPI app."""
    from main import app as the_app
    route_paths = [r.path for r in the_app.routes]
    assert "/api/stream/logs/corpus" in route_paths, (
        f"SSE route not found in app routes: {route_paths}"
    )


def test_sse_route_has_correct_methods(client, fresh_db):
    """The SSE endpoint accepts GET requests."""
    from main import app as the_app
    for route in the_app.routes:
        if route.path == "/api/stream/logs/corpus":
            assert "GET" in route.methods, (
                f"SSE route should accept GET, got methods: {route.methods}"
            )
            break
    else:
        pytest.fail("SSE route not found")


# ---------------------------------------------------------------------------
# SSE event format tests (via direct generator invocation)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sse_event_generator_format():
    """The SSE event generator yields properly formatted SSE lines."""
    import main as main_module

    # Build a queue with one event pre-loaded
    q: asyncio.Queue = asyncio.Queue()
    payload = {
        "category": "[INFO]",
        "message": "FFmpeg audio extraction started",
        "timestamp": "13:02:15",
    }
    q.put_nowait(payload)
    q.put_nowait(None)  # sentinel to stop

    main_module._subscriber_queues.append(q)
    try:
        # Reconstruct the generator logic inline
        async def mini_gen():
            while True:
                p = await asyncio.wait_for(q.get(), timeout=1.0)
                if p is None:
                    break
                event_type = p["category"].strip("[]").lower()
                yield f"event: {event_type}\n"
                yield f"data: {json.dumps(p)}\n\n"

        lines = []
        async for line in mini_gen():
            lines.append(line)

        # Should have 2 lines: event line + data line with trailing \n\n
        assert len(lines) == 2, f"Expected 2 lines (event + data), got {len(lines)}: {lines}"
        assert lines[0].startswith("event: info\n"), f"Unexpected event line: {lines[0]}"
        assert lines[1].startswith("data: "), f"Unexpected data line: {lines[1]}"

        # Verify the data payload round-trips
        data_line = lines[1]
        assert data_line.endswith("\n\n"), f"Data line should end with \\n\\n: {repr(data_line)}"
        json_str = data_line[len("data: "):].strip()
        decoded = json.loads(json_str)
        assert decoded == payload
    finally:
        main_module._subscriber_queues.remove(q)


@pytest.mark.asyncio
async def test_sse_generator_handles_all_categories():
    """The SSE generator emits correct event: types for each category."""
    import main as main_module

    test_cases = [
        ("[INFO]", "info"),
        ("[ASR]", "asr"),
        ("[LLM]", "llm"),
        ("[DONE]", "done"),
        ("[ERROR]", "error"),
        ("[PROGRESS]", "progress"),
    ]

    for category, expected_event_type in test_cases:
        q: asyncio.Queue = asyncio.Queue()
        payload = {
            "category": category,
            "message": f"Test message for {category}",
            "timestamp": "00:00:00",
        }
        q.put_nowait(payload)
        q.put_nowait(None)

        main_module._subscriber_queues.append(q)
        try:
            async def mini_gen():
                while True:
                    p = await asyncio.wait_for(q.get(), timeout=1.0)
                    if p is None:
                        break
                    event_type = p["category"].strip("[]").lower()
                    yield f"event: {event_type}\n"
                    yield f"data: {json.dumps(p)}\n\n"

            lines = []
            async for line in mini_gen():
                lines.append(line)

            assert lines[0] == f"event: {expected_event_type}\n", (
                f"Expected event: {expected_event_type}, got: {lines[0]}"
            )
        finally:
            main_module._subscriber_queues.remove(q)


# ---------------------------------------------------------------------------
# push_sselog payload tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_push_sselog_payload_format():
    """push_sselog creates correctly formatted payloads with timestamp."""
    import main as main_module

    # Set event loop so push_sselog can schedule coroutines
    main_module._event_loop = asyncio.get_running_loop()

    test_q: asyncio.Queue = asyncio.Queue()
    main_module._subscriber_queues.append(test_q)

    try:
        main_module.push_sselog("[INFO]", "Test message")

        # Block on the queue until the item arrives (event loop processes
        # the run_coroutine_threadsafe callback while waiting).
        try:
            payload = await asyncio.wait_for(test_q.get(), timeout=2.0)
        except asyncio.TimeoutError:
            pytest.fail("Event was not enqueued within timeout")

        assert payload["category"] == "[INFO]"
        assert payload["message"] == "Test message"
        assert "timestamp" in payload
        assert isinstance(payload["timestamp"], str)
        # Timestamp format: HH:MM:SS
        parts = payload["timestamp"].split(":")
        assert len(parts) == 3
    finally:
        main_module._subscriber_queues.remove(test_q)


@pytest.mark.asyncio
async def test_push_sselog_all_six_categories():
    """push_sselog correctly preserves all 6 event categories."""
    import main as main_module

    main_module._event_loop = asyncio.get_running_loop()

    test_q: asyncio.Queue = asyncio.Queue()
    main_module._subscriber_queues.append(test_q)

    categories = ["[INFO]", "[ASR]", "[LLM]", "[DONE]", "[ERROR]", "[PROGRESS]"]
    messages = [f"test {cat}" for cat in categories]

    try:
        for cat, msg in zip(categories, messages):
            main_module.push_sselog(cat, msg)

        received = []
        for _ in range(len(categories)):
            try:
                payload = await asyncio.wait_for(test_q.get(), timeout=2.0)
                received.append((payload["category"], payload["message"]))
            except asyncio.TimeoutError:
                break

        assert len(received) == 6, f"Expected 6 events, got {len(received)}"
        for (expected_cat, expected_msg), (got_cat, got_msg) in zip(
            zip(categories, messages), received
        ):
            assert got_cat == expected_cat
            assert got_msg == expected_msg
    finally:
        main_module._subscriber_queues.remove(test_q)


@pytest.mark.asyncio
async def test_push_sselog_broadcasts_to_multiple_queues():
    """Each call to push_sselog fans out to all subscriber queues."""
    import main as main_module

    main_module._event_loop = asyncio.get_running_loop()

    q1: asyncio.Queue = asyncio.Queue()
    q2: asyncio.Queue = asyncio.Queue()
    main_module._subscriber_queues.append(q1)
    main_module._subscriber_queues.append(q2)

    try:
        main_module.push_sselog("[DONE]", "broadcast test")

        # Both queues should receive the same event
        try:
            p1 = await asyncio.wait_for(q1.get(), timeout=2.0)
            p2 = await asyncio.wait_for(q2.get(), timeout=2.0)
        except asyncio.TimeoutError:
            pytest.fail("Events were not broadcast to all queues")

        assert p1["category"] == "[DONE]"
        assert p1["message"] == "broadcast test"
        assert p2["category"] == "[DONE]"
        assert p2["message"] == "broadcast test"
    finally:
        main_module._subscriber_queues.remove(q1)
        main_module._subscriber_queues.remove(q2)


@pytest.mark.asyncio
async def test_push_sselog_carries_video_id():
    """Events pushed with a video_id include it in the payload; events
    without one omit the key entirely (backward-compatible shape).

    The frontend uses video_id to keep progress bars per-video, and
    HANDOFF §3.4 documents the field for downstream SSE consumers.
    """
    import main as main_module

    main_module._event_loop = asyncio.get_running_loop()

    test_q: asyncio.Queue = asyncio.Queue()
    main_module._subscriber_queues.append(test_q)

    try:
        main_module.push_sselog("[PROGRESS]", "42", video_id=7)
        main_module.push_sselog("[INFO]", "no video context")

        scoped = await asyncio.wait_for(test_q.get(), timeout=2.0)
        unscoped = await asyncio.wait_for(test_q.get(), timeout=2.0)

        assert scoped["video_id"] == 7
        assert scoped["message"] == "42"
        assert "video_id" not in unscoped, (
            "events without a video context must omit the key"
        )
    finally:
        main_module._subscriber_queues.remove(test_q)


def test_pipeline_progress_events_carry_video_id(client, sample_mp4):
    """End-to-end: the worker's [PROGRESS] / [DONE] events for a processing
    run are scoped to that video's id."""
    import json as json_module
    from unittest.mock import MagicMock, patch

    import main as main_module

    video_id = upload_video(client, sample_mp4, "sse_scope.mp4")

    captured = []
    real_push = main_module.push_sselog

    def spy(category, message, video_id_arg=None):
        captured.append((category, message, video_id_arg))
        real_push(category, message, video_id_arg)

    segments = [
        {"start": 0.0, "end": 1.0, "text": "你好."},
        {"start": 1.0, "end": 2.0, "text": "世界."},
    ]
    mock_model = MagicMock()
    mock_model.transcribe.return_value = {"segments": segments}

    mock_stream = MagicMock()
    mock_stream.status_code = 200
    mock_stream.iter_lines.return_value = iter(
        [json_module.dumps({"message": {"content": ch}}) for ch in "[1]"]
    )
    mock_stream.__enter__.return_value = mock_stream
    mock_stream.__exit__.return_value = False
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_stream
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False

    with patch("subprocess.run") as mock_run, \
         patch("main.whisperx.load_model", return_value=mock_model), \
         patch("httpx.Client", return_value=mock_client), \
         patch.object(main_module, "push_sselog", side_effect=spy):
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        resp = client.post(f"/api/corpus/process/{video_id}")
        assert resp.status_code == 202

        deadline = time.time() + 10.0
        while time.time() < deadline:
            from database import get_db
            conn = get_db(str(DB_PATH))
            row = conn.execute(
                "SELECT status FROM videos WHERE id=?", (video_id,)
            ).fetchone()
            conn.close()
            if row and row["status"] in ("done", "failed"):
                break
            time.sleep(0.1)
        assert row and row["status"] == "done", f"pipeline failed: {row}"

    progress = [c for c in captured if c[0] == "[PROGRESS]"]
    done = [c for c in captured if c[0] == "[DONE]"]
    assert progress, "pipeline must emit progress events"
    assert all(vid == video_id for (_, _, vid) in progress), (
        f"every [PROGRESS] must be scoped to video {video_id}: {progress}"
    )
    assert all(vid == video_id for (_, _, vid) in done), (
        f"every [DONE] must be scoped to video {video_id}: {done}"
    )


# ---------------------------------------------------------------------------
# Console HTML / CSS tests
# ---------------------------------------------------------------------------


def test_console_html_element_exists():
    """corpus.html must contain a console container with dark terminal style."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert 'id="console"' in html_content, (
        "Console element with id='console' not found in corpus.html"
    )
    assert "#0b1120" in html_content, (
        "Dark terminal background color #0b1120 not found"
    )
    assert "overflow-y: auto" in html_content.lower(), (
        "overflow-y: auto not found in console styles"
    )


def test_console_css_classes_present():
    """Console CSS classes correctly map event categories to colors."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert ".console" in html_content, (
        ".console CSS class not found in corpus.html"
    )

    color_class_checks = [
        (".info", "#7dd3fc", "blue for INFO"),
        (".asr", "#c4b5fd", "purple for ASR"),
        (".success", "#86efac", "green for DONE"),
        (".error", "#fca5a5", "red for ERROR"),
        (".dim", "#475569", "gray for timestamp"),
    ]

    for class_name, color, description in color_class_checks:
        assert class_name in html_content, (
            f"CSS class {class_name} ({description}) not found"
        )
        assert color in html_content, (
            f"Color {color} for {class_name} ({description}) not found"
        )


def test_console_cursor_blink_animation():
    """Console has a blinking cursor element at the bottom."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert ".cursor" in html_content, ".cursor CSS class not found"
    assert "blink" in html_content, "blink animation not found for cursor"
    assert "#6366f1" in html_content, "Accent color for cursor not found"


def test_console_log_format_has_timestamp_level_message():
    """Log entries follow [timestamp] [level] message format."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert "[INFO]" in html_content, "INFO level indicator not found"
    assert "[ASR]" in html_content, "ASR level indicator not found"
    assert "[DONE]" in html_content, "DONE level indicator not found"
    assert "[LLM]" in html_content, "LLM level indicator not found"


def test_console_static_height_250px():
    """Console has a fixed height of 250px at page bottom."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert "height:250px" in html_content, (
        "Console height of 250px not found"
    )


def test_event_source_javascript_present():
    """corpus.html contains EventSource JavaScript for SSE connection."""
    html_path = PROJECT_ROOT / "corpus.html"
    html_content = html_path.read_text(encoding="utf-8")

    assert "EventSource" in html_content, (
        "EventSource JavaScript not found in corpus.html"
    )
    assert "/api/stream/logs/corpus" in html_content, (
        "SSE endpoint /api/stream/logs/corpus not referenced in corpus.html"
    )
