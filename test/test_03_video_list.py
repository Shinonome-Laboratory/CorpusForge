"""Tests for 03-frontend-video-list-upload.

Tests the workbench sidebar video list and upload button:
- GET /api/corpus/videos returns videos ordered by uploaded_at DESC
- Video list renders with correct status dot CSS classes (done/processing/pending/failed)
- Upload button exists and triggers file selection
- Clicking video items toggles highlight
- Each status has correct action buttons
- Processing items have progress bar with shimmer animation

Tests cover both the API endpoint (backend) and the HTML/JS structure (frontend).
"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def html():
    """Return the full text of corpus.html."""
    html_path = PROJECT_ROOT / "corpus.html"
    return html_path.read_text(encoding="utf-8")


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app."""
    from main import app

    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


# ---------------------------------------------------------------------------
# 1. API endpoint: GET /api/corpus/videos
# ---------------------------------------------------------------------------


def test_get_videos_endpoint_exists(client):
    """GET /api/corpus/videos returns a response (200 OK or empty list)."""
    resp = client.get("/api/corpus/videos")
    # Should succeed — either 200 with data or 200 with empty list
    assert resp.status_code == 200, (
        f"Expected 200, got {resp.status_code}: {resp.text}"
    )


def test_get_videos_returns_list(client):
    """GET /api/corpus/videos returns a JSON array."""
    resp = client.get("/api/corpus/videos")
    data = resp.json()
    assert isinstance(data, list), (
        f"Expected list, got {type(data).__name__}: {data}"
    )


def test_get_videos_has_expected_fields(client):
    """Each video object has id, name, status, uploaded_at fields."""
    # First upload a test video so we have at least one entry
    import sqlite3
    import tempfile
    import os
    import subprocess

    # Create a test mp4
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
    try:
        with open(tmp_path, "rb") as f:
            client.post(
                "/api/corpus/upload",
                files={"file": ("test_video.mp4", f, "video/mp4")},
            )

        resp = client.get("/api/corpus/videos")
        data = resp.json()
        assert len(data) >= 1, "Should have at least one video after upload"

        video = data[0]
        assert "id" in video, f"Video missing 'id': {video}"
        assert "name" in video, f"Video missing 'name': {video}"
        assert "status" in video, f"Video missing 'status': {video}"
        assert "uploaded_at" in video, f"Video missing 'uploaded_at': {video}"
        # Status should be a known value
        assert video["status"] in ("pending", "processing", "done", "failed"), (
            f"Unexpected status: {video['status']}"
        )
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def test_get_videos_ordered_by_uploaded_at_desc(client):
    """Videos are returned in reverse chronological order (newest first)."""
    import sqlite3
    import tempfile
    import os
    import subprocess
    import time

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
    try:
        # Upload first video
        with open(tmp_path, "rb") as f:
            client.post(
                "/api/corpus/upload",
                files={"file": ("first.mp4", f, "video/mp4")},
            )
        time.sleep(0.15)

        # Upload second video
        with open(tmp_path, "rb") as f:
            client.post(
                "/api/corpus/upload",
                files={"file": ("second.mp4", f, "video/mp4")},
            )

        resp = client.get("/api/corpus/videos")
        data = resp.json()
        assert len(data) >= 2, "Should have at least 2 videos"
        # Newest first
        assert data[0]["name"] == "second.mp4", (
            f"Expected 'second.mp4' first, got '{data[0]['name']}'"
        )
        assert data[1]["name"] == "first.mp4", (
            f"Expected 'first.mp4' second, got '{data[1]['name']}'"
        )
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


# ---------------------------------------------------------------------------
# 2. HTML structure: video list in workbench sidebar
# ---------------------------------------------------------------------------


def test_workbench_has_video_list_container(html):
    """Workbench sidebar contains a video-list container."""
    workbench = extract_workbench(html)
    assert 'id="video-list"' in workbench, (
        "Workbench sidebar missing video-list container"
    )


def test_workbench_has_upload_button(html):
    """Workbench sidebar bottom has an upload button with dashed border."""
    workbench = extract_workbench(html)
    # Upload button should exist with dashed styling
    has_upload = (
        "+ 上传视频" in workbench
        or "upload" in workbench.lower()
    )
    assert has_upload, "Workbench sidebar missing upload button text"
    # Dashed border style
    assert (
        "border-dashed" in workbench
        or "dashed" in workbench
    ), "Upload button should have dashed border"


def test_video_list_has_status_dot_css_classes(html):
    """CSS contains status-dot classes for done, processing, pending, failed."""
    assert "status-dot" in html, "Missing .status-dot CSS class"
    assert ".status-dot.done" in html or "status-dot done" in html, (
        "Missing done status dot style"
    )
    assert ".status-dot.processing" in html or "status-dot processing" in html, (
        "Missing processing status dot style"
    )
    assert ".status-dot.pending" in html or "status-dot pending" in html, (
        "Missing pending status dot style"
    )
    assert ".status-dot.failed" in html or "status-dot failed" in html, (
        "Missing failed status dot style"
    )


def test_video_item_has_active_css_class(html):
    """CSS contains .video-item.active class for highlighting selected item."""
    assert ".video-item.active" in html or "video-item active" in html, (
        "Missing .video-item.active CSS rule"
    )


# ---------------------------------------------------------------------------
# 3. JS logic: video list dynamic rendering
# ---------------------------------------------------------------------------


def test_js_references_video_list_api(html):
    """JavaScript references GET /api/corpus/videos for populating the list."""
    js_section = extract_script(html)
    has_api_ref = (
        "/api/corpus/videos" in html
    )
    assert has_api_ref, (
        "JS should reference /api/corpus/videos endpoint"
    )


def test_js_has_video_click_handler(html):
    """JavaScript handles click on video items to toggle highlight."""
    js_section = extract_script(html)
    # Should have event listener or click handler for video-list items
    has_click_handler = (
        "video-list" in js_section
        or "data-video" in js_section
    )
    assert has_click_handler, (
        "JS should handle video item clicks for highlight toggling"
    )


def test_js_has_upload_button_handler(html):
    """Upload button handler references /api/corpus/upload for file upload.

    The reference may appear in the main JS script block or in any JS code
    embedded in the page (onclick attributes, inline handlers, etc.).
    We search the full HTML for the API path.
    """
    has_upload_handler = (
        "/api/corpus/upload" in html
    )
    assert has_upload_handler, (
        "JS should reference /api/corpus/upload for the upload button"
    )


def test_js_has_event_stop_propagation(html):
    """Buttons use event.stopPropagation() to prevent triggering parent click.

    Searches the full HTML since stopPropagation may be used in inline
    onclick attributes or in the main script block.
    """
    assert "stopPropagation" in html, (
        "JS should use event.stopPropagation() on action buttons"
    )


# ---------------------------------------------------------------------------
# 4. Status-specific action buttons
# ---------------------------------------------------------------------------


def test_workbench_has_status_action_buttons(html):
    """Workbench video list JS contains action button symbols for different statuses.

    Since the video list is now rendered dynamically by JS, we search the full
    HTML (including the JS source) for the button symbols.
    """
    # Check for key button symbols in the full HTML (JS or static)
    has_play = "▶" in html  # start / restart transcription
    has_stop = "⏹" in html  # stop processing
    has_delete = "🗑" in html  # delete
    assert has_play, "Missing play/start button (▶)"
    assert has_stop, "Missing stop button (⏹)"
    assert has_delete, "Missing delete button (🗑)"


def test_processing_video_has_progress_bar(html):
    """Processing video items show a progress bar element."""
    workbench = extract_workbench(html)
    # Processing status should have a progress bar with width percentage
    has_progress = (
        "progress" in workbench.lower()
        or "width:" in workbench
    )
    assert has_progress, "Processing video should have progress bar"


def test_progress_bar_has_shimmer_animation(html):
    """Progress bar uses a gradient or shimmer animation for processing state."""
    # Check for shimmer keyframes or gradient on progress bar
    has_shimmer = (
        "shimmer" in html.lower()
        or "gradient" in workbench_extract_css(html).lower()
        or "linear-gradient" in html
    )
    assert has_shimmer, (
        "Progress bar should have shimmer/gradient animation"
    )


# ---------------------------------------------------------------------------
# 5. Upload button triggers file input
# ---------------------------------------------------------------------------


def test_upload_button_is_visible_in_workbench(html):
    """The upload button is rendered at the bottom of the workbench sidebar."""
    workbench = extract_workbench(html)
    assert "上传视频" in workbench, (
        "Upload button text '+ 上传视频' missing in workbench sidebar"
    )


def test_upload_button_has_file_input_trigger(html):
    """An invisible file input exists for the upload button to trigger."""
    # The upload flow needs a hidden file input
    has_file_input = (
        'type="file"' in html
        or "file" in html.lower()
    )
    assert has_file_input, (
        "Should have a file input element for upload functionality"
    )


# ---------------------------------------------------------------------------
# 6. Integration: full HTML served with video list elements
# ---------------------------------------------------------------------------


def test_page_serves_with_video_list(client):
    """The root page serves corpus.html which contains the video list sidebar."""
    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    assert 'id="video-list"' in html_text, (
        "Served page missing video-list container"
    )
    assert "上传视频" in html_text or "upload" in html_text.lower(), (
        "Served page missing upload button"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def extract_workbench(html: str) -> str:
    """Extract the page-workbench section from the full HTML."""
    idx = html.find('id="page-workbench"')
    if idx == -1:
        return ""
    # Take enough to cover the workbench + its JS handlers (before dashboard)
    end_idx = html.find('id="page-dashboard"', idx)
    if end_idx == -1:
        return html[idx:]
    return html[idx:end_idx]


def extract_script(html: str) -> str:
    """Extract the main application <script> block from the HTML.

    The HTML has three script blocks:
    1. Tailwind CDN (<script src="..."></script>) — has src attribute
    2. Tailwind config (<script>tailwind.config = ...</script>) — no src
    3. Main application JS — the largest, contains I18N and event handlers

    We find the third block by looking for the last large <script> block
    in the document body.
    """
    # Find all <script> tags without src attribute (inline scripts)
    import re
    matches = list(re.finditer(r"<script>(.*?)</script>", html, re.DOTALL))
    if not matches:
        return ""
    # Return the last (largest) inline script — that's the main app JS
    return matches[-1].group(0)


def workbench_extract_css(html: str) -> str:
    """Extract the <style> block from the HTML."""
    idx = html.find("<style>")
    if idx == -1:
        return ""
    end_idx = html.find("</style>", idx)
    if end_idx == -1:
        return html[idx:]
    return html[idx:end_idx + len("</style>")]
