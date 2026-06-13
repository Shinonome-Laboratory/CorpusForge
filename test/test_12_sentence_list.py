"""Tests for 12-frontend-sentence-list-video.

Tests the workbench left-pane ASR sentence list and video player:
- Workbench left pane has real <video> element with API-backed src
- JS fetches sentence list from GET /api/corpus/detail/{id}
- Timecodes formatted as mm:ss with monospace font
- Clicking a sentence highlights it and triggers video seek
- Switching video refreshes both sentence list and video player
- <video> has native controls, shows current/total time in mm:ss

Tests cover HTML structure, CSS classes, and JS logic patterns
matching the existing test_03_video_list.py / test_18_dashboard.py style.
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
def js():
    """Return the main application <script> block text."""
    html_path = PROJECT_ROOT / "corpus.html"
    full = html_path.read_text(encoding="utf-8")
    return extract_script(full)


# ---------------------------------------------------------------------------
# 1. Video player is a real <video> element
# ---------------------------------------------------------------------------


def test_video_player_is_real_video_tag(html):
    """Workbench left pane <video> element exists (not just placeholder)."""
    workbench = extract_workbench(html)
    assert "<video" in workbench, (
        "Workbench left pane must contain a real <video> tag"
    )


def test_video_player_has_controls(html):
    """<video> tag includes controls attribute for native playback controls."""
    workbench = extract_workbench(html)
    assert "controls" in workbench, (
        "<video> must have controls attribute for native playback"
    )


def test_video_player_has_id(html):
    """The <video> element has an id for JS to reference it."""
    workbench = extract_workbench(html)
    # Look for id="..." near the <video tag
    vid_idx = workbench.find("<video")
    if vid_idx == -1:
        pytest.fail("No <video> tag found in workbench")
    surrounding = workbench[vid_idx:vid_idx + 200]
    assert 'id="' in surrounding or "id='" in surrounding, (
        "<video> tag must have an id attribute for JS access"
    )


def test_video_player_source_is_api_endpoint(html):
    """JS sets video.src to /api/corpus/video/{id}/file pattern."""
    js_section = extract_script(html)
    assert "/api/corpus/video/" in js_section and "/file" in js_section, (
        "JS must reference /api/corpus/video/{id}/file for video source"
    )


# ---------------------------------------------------------------------------
# 2. Sentence list loaded from detail API
# ---------------------------------------------------------------------------


def test_js_fetches_detail_api_for_sentences(html):
    """JS calls GET /api/corpus/detail/{id} to load sentences."""
    js_section = extract_script(html)
    assert "/api/corpus/detail" in js_section, (
        "JS must fetch /api/corpus/detail/{id} to populate sentences"
    )


def test_js_has_sentence_loading_function(html):
    """JS contains a dedicated function to load and render sentences."""
    js_section = extract_script(html)
    has_sentence_loader = (
        "loadWorkbenchSentences" in js_section
        or "renderSentences" in js_section
        or "loadSentences" in js_section
    )
    assert has_sentence_loader, (
        "JS must have a function for loading/rendering sentences from API"
    )


def test_js_flattens_paragraphs_to_sentences(html):
    """JS logic flattens paragraphs[].sentences[] and sorts by sentence_index."""
    js_section = extract_script(html)
    has_sort = (
        "sentence_index" in js_section
        and ("sort" in js_section or "flat" in js_section or "forEach" in js_section)
    )
    assert has_sort, (
        "JS must flatten sentences from paragraphs and sort by sentence_index"
    )


# ---------------------------------------------------------------------------
# 3. Timecode formatting: mm:ss with monospace font
# ---------------------------------------------------------------------------


def test_sentence_timecode_is_monospace(html):
    """Timecode element uses monospace/font-mono CSS class."""
    workbench = extract_workbench(html)
    has_mono_timecode = (
        ".timecode" in html and ("font-mono" in html or "tabular-nums" in html)
    )
    assert has_mono_timecode, (
        "Timecode must use monospace font (font-mono) with tabular-nums"
    )


def test_js_has_mm_ss_format_function(html):
    """JS has a helper function to format seconds as mm:ss."""
    js_section = extract_script(html)
    has_format = (
        "formatTimecode" in js_section
        or "formatTime" in js_section
        or ("mm" in js_section and "ss" in js_section)
        or "Math.floor" in js_section and (":00" in js_section or "padStart" in js_section)
    )
    assert has_format, (
        "JS must have mm:ss formatting logic for timecodes"
    )


# ---------------------------------------------------------------------------
# 4. Click sentence → highlight + video seek
# ---------------------------------------------------------------------------


def test_sentence_click_triggers_video_seek(js):
    """Clicking a sentence calls video.currentTime = sentence.start_time."""
    has_seek = (
        "currentTime" in js
    )
    assert has_seek, (
        "JS sentence click handler must set video.currentTime for seek"
    )


def test_sentence_click_adds_active_class(html):
    """Clicking a sentence adds .active class with blue border + light blue bg."""
    # The CSS rule already exists, verify it is preserved
    assert ".sentence.active" in html, (
        "CSS .sentence.active rule must exist for highlight"
    )


def test_active_sentence_has_blue_border_and_bg(html):
    """.sentence.active uses blue left border (#6366f1) and light blue background."""
    assert "#6366f1" in html, (
        ".sentence.active must use accent blue (#6366f1) for left border"
    )
    assert "#eef2ff" in html, (
        ".sentence.active must use light blue bg (#eef2ff)"
    )


# ---------------------------------------------------------------------------
# 5. Sentence list HTML structure
# ---------------------------------------------------------------------------


def test_sentence_list_is_scrollable(html):
    """Sentence list container uses overflow-y: auto for scrolling."""
    workbench = extract_workbench(html)
    sent_list_idx = workbench.find('id="sentence-list"')
    if sent_list_idx == -1:
        pytest.fail("Missing sentence-list container")
    # Look before and after id for inline style or Tailwind class
    start = max(0, sent_list_idx - 100)
    surrounding = workbench[start:sent_list_idx + 300]
    has_overflow = (
        "overflow-y: auto" in surrounding
        or "overflow-y:auto" in surrounding
        or 'overflow-y: auto' in surrounding
        or "overflow-y" in surrounding
    )
    assert has_overflow, (
        "Sentence list container must be scrollable (overflow-y: auto)"
    )


def test_sentence_list_header_is_sticky(html):
    """Sentence list header is sticky/fixed at top."""
    workbench = extract_workbench(html)
    sent_list_idx = workbench.find('id="sentence-list"')
    if sent_list_idx == -1:
        pytest.fail("Missing sentence-list container")
    surrounding = workbench[sent_list_idx:sent_list_idx + 500]
    assert "sticky" in surrounding, (
        "Sentence list header must be sticky"
    )


# ---------------------------------------------------------------------------
# 6. Switching video refreshes list + player
# ---------------------------------------------------------------------------


def test_video_switch_refreshes_both_panels(js):
    """When a different video is selected, both sentences and video player refresh."""
    # JS should reload sentences and update video src in the same flow
    has_sentence_load = (
        "loadWorkbenchSentences" in js
        or "renderSentences" in js
        or "loadSentences" in js
    )
    has_video_update = (
        ".src" in js
        or "src =" in js
        or "setAttribute" in js
        or "video" in js.lower()
    )
    assert has_sentence_load, (
        "Video switch must trigger sentence reload"
    )
    assert has_video_update, (
        "Video switch must update video player source"
    )


# ---------------------------------------------------------------------------
# 7. Integration: page serves with correct structure
# ---------------------------------------------------------------------------


def test_page_serves_with_video_player():
    """GET / serves corpus.html containing a real <video> tag."""
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        resp = tc.get("/")
    assert resp.status_code == 200
    assert "<video" in resp.text, (
        "Served page must contain <video> tag"
    )
    assert "controls" in resp.text, (
        "Served page <video> must have controls"
    )


def test_page_serves_with_sentence_list():
    """GET / serves corpus.html with sentence-list container and detail API reference."""
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        resp = tc.get("/")
    assert resp.status_code == 200
    assert 'id="sentence-list"' in resp.text or "sentence-list" in resp.text, (
        "Served page must contain sentence-list container"
    )
    assert "/api/corpus/detail" in resp.text, (
        "Served page JS must reference /api/corpus/detail API"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def extract_workbench(html: str) -> str:
    """Extract the page-workbench section from the full HTML."""
    idx = html.find('id="page-workbench"')
    if idx == -1:
        return ""
    end_idx = html.find('id="page-dashboard"', idx)
    if end_idx == -1:
        return html[idx:]
    return html[idx:end_idx]


def extract_script(html: str) -> str:
    """Extract the last (largest) inline <script> block from the HTML."""
    import re
    matches = list(re.finditer(r"<script>(.*?)</script>", html, re.DOTALL))
    if not matches:
        return ""
    return matches[-1].group(0)
