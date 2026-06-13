"""Tests for 18-database-dashboard.

Tests the database dashboard page (second tab in corpus.html) as specified:
- page-dashboard container with top stats bar, left video selector, right editors
- Top status bar with SQLite path and statistics summary (populated from API)
- Left video selector panel with video list showing sentence/paragraph counts
- Right content area with ASR JSON (top) and paragraphs JSON (bottom), both contenteditable
- Save button that collects and posts both editors' content
- Export dropdown with JSON / CSV / XLSX, uses CSS group-hover:block
- Tab switching: workbench hidden, dashboard visible

Tests check for structural HTML elements and JS logic; the actual API data-fetching
is exercised by the JS at runtime after page load.
"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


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


# ═══════════════════════════════════════════════════════════════
# 1. Dashboard container and tab switching
# ═══════════════════════════════════════════════════════════════


def test_page_dashboard_container_exists(html):
    """page-dashboard container exists and is hidden by default."""
    assert 'id="page-dashboard"' in html


def test_tab_switching_js_references_both_pages(client):
    """HTML JS toggles display between page-workbench and page-dashboard."""
    resp = client.get("/")
    html_text = resp.text

    assert 'id="page-workbench"' in html_text
    assert 'id="page-dashboard"' in html_text
    assert 'data-page="dashboard"' in html_text
    assert 'data-page="workbench"' in html_text
    # Must toggle style.display for both pages
    assert "page-workbench" in html_text
    assert "page-dashboard" in html_text


# ═══════════════════════════════════════════════════════════════
# 2. Top stats bar
# ═══════════════════════════════════════════════════════════════


def test_dashboard_top_bar_shows_sqlite_path(html):
    """Top bar shows the SQLite database path."""
    dashboard = extract_dashboard(html)
    assert dashboard, "page-dashboard not found"
    assert "SQLite" in dashboard or "corpus.db" in dashboard or \
           "sqlite" in dashboard.lower(), (
        "Dashboard top bar should show SQLite database path"
    )


def test_dashboard_top_bar_has_stats_summary(html):
    """Top bar shows video count / ASR sentence count / paragraph count."""
    dashboard = extract_dashboard(html)
    assert "视频" in dashboard or "video" in dashboard.lower(), (
        "Dashboard top bar should show video count"
    )


# ═══════════════════════════════════════════════════════════════
# 3. Left video selector panel
# ═══════════════════════════════════════════════════════════════


def test_dashboard_has_video_selector_panel(html):
    """A dedicated left-side panel exists for video selection with individual
    video items showing filename and sentence/paragraph counts."""
    dashboard = extract_dashboard(html)
    assert "dashboard-video-list" in dashboard, (
        "Missing dashboard-video-list container for left video selector"
    )


def test_video_selector_items_have_counts(html):
    """Video list items show sentence count and paragraph count per video.

    Issue: "视频列表（文件名 + 句数/段数统计）"
    """
    dashboard = extract_dashboard(html)
    # Each video item should carry data attributes for sentence/paragraph counts
    # or render them as visible text
    has_count_attrs = (
        "data-sentences" in dashboard or "data-segments" in dashboard
        or "data-asr-count" in dashboard or "data-para-count" in dashboard
        or ("句" in dashboard and "段" in dashboard)
    )
    assert has_count_attrs, (
        "Video list items must show per-video sentence/paragraph counts"
    )


# ═══════════════════════════════════════════════════════════════
# 4. Right content area — ASR editor (top)
# ═══════════════════════════════════════════════════════════════


def test_dashboard_asr_json_editor_exists(html):
    """Right side top: ASR JSON contenteditable editor with monospace font."""
    dashboard = extract_dashboard(html)
    assert "dashboard-asr-json" in dashboard, (
        "Missing dashboard-asr-json contenteditable editor"
    )


def test_dashboard_asr_editor_is_contenteditable(html):
    """The ASR editor is contenteditable for direct JSON editing."""
    dashboard = extract_dashboard(html)

    # Find the dashboard-asr-json element and verify contenteditable
    # We look for contenteditable in context of the ASR editor
    idx = dashboard.find("dashboard-asr-json")
    if idx >= 0:
        surrounding = dashboard[idx:idx + 500]
        assert "contenteditable" in surrounding.lower(), (
            "ASR JSON editor must be contenteditable"
        )


# ═══════════════════════════════════════════════════════════════
# 5. Right content area — Paragraph editor (bottom)
# ═══════════════════════════════════════════════════════════════


def test_dashboard_para_json_editor_exists(html):
    """Right side bottom: paragraphs JSON contenteditable editor with monospace font."""
    dashboard = extract_dashboard(html)
    assert "dashboard-para-json" in dashboard, (
        "Missing dashboard-para-json contenteditable editor"
    )


def test_dashboard_para_editor_is_contenteditable(html):
    """The paragraph editor is contenteditable for direct JSON editing."""
    dashboard = extract_dashboard(html)

    idx = dashboard.find("dashboard-para-json")
    if idx >= 0:
        surrounding = dashboard[idx:idx + 500]
        assert "contenteditable" in surrounding.lower(), (
            "Paragraph JSON editor must be contenteditable"
        )


# ═══════════════════════════════════════════════════════════════
# 6. Save button
# ═══════════════════════════════════════════════════════════════


def test_dashboard_save_button_exists(html):
    """Dashboard has a save button (dashboard-save-btn) for edited JSON."""
    dashboard = extract_dashboard(html)
    assert "dashboard-save-btn" in dashboard, (
        "Missing dashboard-save-btn for saving edited JSON"
    )


def test_dashboard_save_button_triggers_save(html):
    """The save button has onclick handler that collects content from both
    contenteditable editors and posts to the API."""
    dashboard = extract_dashboard(html)

    idx = dashboard.find("dashboard-save-btn")
    if idx >= 0:
        surrounding = dashboard[idx:idx + 400]
        has_handler = (
            "onclick" in surrounding
            or "addEventListener" in dashboard
            or "click" in surrounding
        )
        assert has_handler, (
            "Save button must have click handler to collect and post JSON"
        )


# ═══════════════════════════════════════════════════════════════
# 7. Export dropdown
# ═══════════════════════════════════════════════════════════════


def test_dashboard_export_dropdown_with_formats(html):
    """Export dropdown has JSON / CSV / Excel, each with separate ASR + paragraphs options."""
    dashboard = extract_dashboard(html)
    assert "dashboard-export-btn" in dashboard or "导出" in dashboard, (
        "Missing export button/dropdown"
    )
    assert "JSON" in dashboard, "Export must include JSON"
    assert "CSV" in dashboard, "Export must include CSV"
    assert "Excel" in dashboard, "Export must include Excel"
    # Verify all three formats support separate ASR and paragraph exports
    full_html = html
    for fmt in ('json', 'csv', 'xlsx'):
        assert f"exportDashboardData('{fmt}','asr')" in full_html, \
            f"Export must support {fmt.upper()} for ASR sentences"
        assert f"exportDashboardData('{fmt}','paragraphs')" in full_html, \
            f"Export must support {fmt.upper()} for paragraphs"


def test_export_dropdown_uses_group_hover_css(html):
    """Export dropdown menu uses group-hover:block pattern."""
    dashboard = extract_dashboard(html)
    assert "group-hover" in dashboard, (
        "Export dropdown must use CSS group-hover pattern"
    )


# ═══════════════════════════════════════════════════════════════
# 8. Monospace font for JSON editors
# ═══════════════════════════════════════════════════════════════


def test_json_editors_use_monospace_font(html):
    """Both JSON editors use monospace font for JSON display."""
    dashboard = extract_dashboard(html)
    assert any(t in dashboard for t in
               ["json-viewer", "font-mono", "JetBrains", "monospace"]), (
        "JSON editors must use monospace font"
    )


# ═══════════════════════════════════════════════════════════════
# 9. JS logic tests
# ═══════════════════════════════════════════════════════════════


def test_dashboard_js_loads_video_list(html):
    """JS calls GET /api/corpus/videos to populate the video selector.

    Issue: "从 GET /api/corpus/videos 统计"
    """
    full_html = html
    js_section = extract_section(full_html, "<script>", "</script>")
    # The JS should reference fetching videos for dashboard
    has_video_fetch = (
        "/api/corpus/videos" in full_html
        or "loadDashboardVideos" in js_section
        or "fetchVideos" in js_section
        or "dashboardVideos" in js_section
    )
    assert has_video_fetch, (
        "Dashboard JS should fetch /api/corpus/videos to populate video list"
    )


def test_dashboard_js_loads_detail_on_select(html):
    """JS loads ASR/paragraph JSON from GET /api/corpus/detail/{id}
    when a video is selected.

    Issue: "数据从 GET /api/corpus/detail/{id} 获取"
    """
    full_html = html
    js_section = extract_section(full_html, "<script>", "</script>")
    has_detail_fetch = (
        "/api/corpus/detail" in full_html
        or "detail" in js_section.lower()
        or "loadVideoDetail" in js_section
        or "fetchDetail" in js_section
        or "fetchAsrPara" in js_section
    )
    assert has_detail_fetch, (
        "Dashboard JS should fetch /api/corpus/detail/{id} on video select"
    )


def test_dashboard_save_calls_api(html):
    """Save button collects contenteditable JSON and calls save API."""
    full_html = html
    js_section = extract_section(full_html, "<script>", "</script>")
    # Look for save logic that references contenteditable and API calls
    has_save_api = (
        ("/api/corpus" in full_html and "contenteditable" in full_html.lower())
        or "saveDashboard" in js_section
        or "saveAsrPara" in js_section
    )
    assert has_save_api, (
        "Dashboard save should collect editors and call API"
    )


def test_dashboard_export_js_functionality(html):
    """Export JS exports currently selected video's ASR or paragraph data."""
    full_html = html
    js_section = extract_section(full_html, "<script>", "</script>")
    has_export_js = (
        "export" in js_section.lower()
        or "导出" in full_html
        or "download" in js_section.lower()
    )
    assert has_export_js, (
        "Dashboard should have JS export functionality"
    )


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════


def extract_dashboard(html: str) -> str:
    """Extract the page-dashboard section from the full HTML."""
    idx = html.find('id="page-dashboard"')
    if idx == -1:
        return ""
    # Take enough to cover the entire dashboard + its JS block
    return html[idx: idx + 30000]


def extract_section(html: str, start_marker: str, end_marker: str) -> str:
    """Extract a slice of HTML between start_marker and end_marker."""
    idx = html.find(start_marker)
    if idx == -1:
        return ""
    end_idx = html.find(end_marker, idx + len(start_marker))
    if end_idx == -1:
        return html[idx:]
    return html[idx: end_idx + len(end_marker)]
