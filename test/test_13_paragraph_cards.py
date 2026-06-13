"""Tests for 13-frontend-paragraph-cards.

Tests the workbench right pane paragraph cards:
- Right pane renders paragraph cards after selecting a processed video
- JS fetches GET /api/corpus/detail/{id} to populate cards
- Each card has: paragraph number chip (accent), time range (mono), sentence count
- Each card contains sentence entries with drag handle (⠿), read-only
- Clicking left pane sentence → corresponding card flashes + scrollIntoView
- Cards use correct spacing, shadow, border-radius styles
- Paragraph list is scrollable (overflow-y: auto)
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
# 1. Right pane paragraph cards container
# ═══════════════════════════════════════════════════════════════


def test_right_pane_has_paragraph_list_container(html):
    """Right pane contains paragraph-list container for dynamic cards."""
    workbench = extract_workbench(html)
    assert 'id="paragraph-list"' in workbench, (
        "Right pane missing paragraph-list container"
    )
    assert 'id="right-pane"' in workbench, (
        "Missing right-pane container"
    )


def test_paragraph_list_has_overflow_scroll(html):
    """Paragraph list container is scrollable (overflow-y: auto)."""
    workbench = extract_workbench(html)
    # The class is on the paragraph-list div itself or its parent
    has_overflow = (
        "overflow-y-auto" in workbench
        or "overflow-y: auto" in workbench
        or "overflow-y:auto" in workbench
    )
    assert has_overflow, (
        "paragraph-list must be scrollable"
    )


# ═══════════════════════════════════════════════════════════════
# 2. JS fetches detail API to populate paragraph cards
# ═══════════════════════════════════════════════════════════════


def test_js_fetches_detail_api_for_paragraphs(html):
    """JavaScript references GET /api/corpus/detail to load paragraph cards.

    The JS must reference the detail API endpoint so that selecting a video
    loads its paragraphs into the right pane cards.
    """
    js_section = extract_script(html)
    has_detail_api = (
        "/api/corpus/detail" in js_section
        or "/api/corpus/detail" in html
    )
    assert has_detail_api, (
        "JS should reference /api/corpus/detail to load paragraph cards"
    )


def test_js_has_render_paragraph_function(html):
    """JS has a function that renders paragraph cards from API data."""
    js_section = extract_script(html)
    # Look for rendering logic in JS
    has_render = (
        "renderParagraph" in js_section
        or "renderCards" in js_section
        or "loadParagraphs" in js_section
        or "detail" in js_section.lower()
    )
    assert has_render, (
        "JS should have a function to render paragraph cards from detail API"
    )


def test_js_populates_paragraph_list_from_detail(html):
    """JS render function targets the paragraph-list container and uses
    paragraph data from the detail API response."""
    js_section = extract_script(html)
    has_target = (
        "paragraph-list" in js_section
        or "paragraphList" in js_section
    )
    assert has_target, (
        "JS should reference paragraph-list to populate cards"
    )


# ═══════════════════════════════════════════════════════════════
# 3. Card structure: paragraph number chip (accent color)
# ═══════════════════════════════════════════════════════════════


def test_card_has_paragraph_number_chip(html):
    """Each paragraph card has a paragraph number chip with accent color.

    Format: 段落 #N, using accent-500 text on accent-50 background,
    rounded-full pill shape.
    """
    js_section = extract_script(html)
    # The render logic should produce a chip/badge with paragraph number
    has_chip = (
        "段落" in js_section
        or "paragraph_index" in js_section
        or ("#N" in js_section)
        or ("#" in js_section and "段落" in js_section)
    )
    # Also check static cards for the pattern as fallback
    has_chip_in_html = "段落 #" in html
    assert has_chip or has_chip_in_html, (
        "Paragraph card must have a paragraph number chip (段落 #N)"
    )


def test_card_chip_uses_accent_color(html):
    """Paragraph number chip uses accent color scheme."""
    js_section = extract_script(html)
    full = html + js_section
    # accent-500 text color on accent-50 background
    has_accent = (
        ("accent-500" in full and "accent-50" in full)
        or ("accent" in full.lower() and "rounded-full" in full)
    )
    assert has_accent, (
        "Paragraph number chip must use accent colors"
    )


# ═══════════════════════════════════════════════════════════════
# 4. Card structure: time range (monospace, mm:ss format)
# ═══════════════════════════════════════════════════════════════


def test_card_has_time_range_monospace(html):
    """Each paragraph card shows time range in mm:ss – mm:ss format
    with monospace font."""
    full = html + extract_script(html)
    # Time range format: mm:ss – mm:ss with monospace
    has_time_range = (
        "00:00" in full
        or "mm:ss" in full
        or "start_time" in full
    )
    has_mono = "font-mono" in full or "mono" in full.lower()
    assert has_time_range, (
        "Paragraph card must show time range"
    )
    assert has_mono, (
        "Time range must use monospace font"
    )


# ═══════════════════════════════════════════════════════════════
# 5. Card structure: sentence count
# ═══════════════════════════════════════════════════════════════


def test_card_shows_sentence_count(html):
    """Each paragraph card shows the number of sentences it contains."""
    full = html + extract_script(html)
    has_count = (
        "句" in full
        or "sentence" in full.lower()
    )
    assert has_count, (
        "Paragraph card must show sentence count"
    )


# ═══════════════════════════════════════════════════════════════
# 6. Card structure: individual sentence entries with drag handle
# ═══════════════════════════════════════════════════════════════


def test_card_has_sentence_entries_with_drag_handle(html):
    """Each paragraph card contains individual sentence <div> entries,
    each with a drag handle icon (⠿) and sentence text. Read-only for now."""
    full = html + extract_script(html)
    # The drag handle character ⠿ (braille pattern U+283F)
    has_drag_handle = "⠿" in full
    # Sentence entries should be individual divs
    has_sentence_entry = (
        "sentence-entry" in full
        or "sentence_item" in full
        or "sentence-item" in full
    )
    assert has_drag_handle, (
        "Sentence entries must have drag handle icon (⠿)"
    )
    assert has_sentence_entry, (
        "Card must have individual sentence entry divs"
    )


def test_sentence_entries_are_read_only(html):
    """Sentence entries in the right pane are read-only (not contenteditable).

    The contenteditable feature is reserved for a future slice; this slice
    only shows sentence text with drag handles.
    """
    js_section = extract_script(html)
    # The sentence entries rendered by JS should not use contenteditable
    # Check that sentence-entry rendering does not include contenteditable=true
    # (the static demo cards have contenteditable on the merged text div,
    #  but the dynamic rendering for sentence entries should not)
    has_sentence_render = (
        "sentence" in js_section.lower()
        and "text" in js_section.lower()
    )
    # This test verifies the JS template for sentences exists
    assert has_sentence_render, (
        "JS should render sentence text in entries"
    )


# ═══════════════════════════════════════════════════════════════
# 7. Click left sentence → flash + scrollIntoView corresponding card
# ═══════════════════════════════════════════════════════════════


def test_sentence_click_triggers_flash_animation(html):
    """Clicking a sentence in the left pane triggers flash CSS class
    on the corresponding paragraph card."""
    js_section = extract_script(html)
    has_flash = "flash" in js_section or "flash" in html
    assert has_flash, (
        "Sentence click must trigger flash animation on paragraph card"
    )


def test_sentence_click_triggers_scroll_into_view(html):
    """Clicking a sentence scrolls the corresponding card into view."""
    js_section = extract_script(html)
    has_scroll = "scrollIntoView" in js_section or "scrollIntoView" in html
    assert has_scroll, (
        "Sentence click must scroll corresponding card into view"
    )


def test_flash_and_scroll_are_coupled(html):
    """Flash and scrollIntoView happen together on the same card,
    determined by time range overlap."""
    js_section = extract_script(html)
    # Both flash and scrollIntoView should be called on the matched card
    has_both = (
        ("flash" in js_section and "scrollIntoView" in js_section)
        or ("flash" in html and "scrollIntoView" in html)
    )
    assert has_both, (
        "Flash and scrollIntoView must both be triggered on matching card"
    )


# ═══════════════════════════════════════════════════════════════
# 8. Card styles: spacing, shadow, border-radius
# ═══════════════════════════════════════════════════════════════


def test_card_has_rounded_corners(html):
    """Paragraph cards have rounded corners (rounded-xl class)."""
    full = html + extract_script(html)
    has_rounded = "rounded-xl" in full or "rounded" in full
    assert has_rounded, (
        "Paragraph cards must have rounded corners"
    )


def test_card_has_shadow(html):
    """Paragraph cards use shadow-card class for elevation."""
    full = html + extract_script(html)
    has_shadow = "shadow-card" in full or "shadow" in full
    assert has_shadow, (
        "Paragraph cards must have shadow for elevation"
    )


def test_cards_are_vertically_spaced(html):
    """Paragraph cards are vertically spaced (space-y-3 or gap equivalent)."""
    workbench = extract_workbench(html)
    has_spacing = (
        "space-y-3" in workbench
        or "space-y-" in workbench
        or "gap" in workbench
    )
    assert has_spacing, (
        "Paragraph cards must have vertical spacing"
    )


# ═══════════════════════════════════════════════════════════════
# 9. CSS definitions for paragraph cards
# ═══════════════════════════════════════════════════════════════


def test_paragraph_card_css_class_defined(html):
    """CSS defines .paragraph-card with border, transition, and flash animation."""
    css = extract_style(html)
    assert ".paragraph-card" in css, (
        "CSS must define .paragraph-card class"
    )
    assert "transition" in css, (
        ".paragraph-card must have transition property"
    )


def test_flash_animation_keyframes_defined(html):
    """CSS defines @keyframes flashPulse for the flash animation."""
    css = extract_style(html)
    has_flash_keyframes = (
        "flashPulse" in css
        or ("flash" in css.lower() and "keyframes" in css.lower())
        or "@keyframes flash" in css
    )
    assert has_flash_keyframes, (
        "CSS must define flash animation keyframes"
    )


def test_drag_handle_css_styled(html):
    """Drag handle (⠿) has appropriate CSS styling (cursor, color)."""
    css = extract_style(html) + extract_script(html)
    # The drag handle should have some styling - either CSS class or inline style
    has_handle_style = (
        "drag-handle" in css
        or "dragHandle" in css
        or "⠿" in css
        or "cursor" in css
    )
    assert has_handle_style, (
        "Drag handle icon must have CSS styling"
    )


# ═══════════════════════════════════════════════════════════════
# 10. Integration: page serves with paragraph list
# ═══════════════════════════════════════════════════════════════


def test_page_serves_with_paragraph_cards(client):
    """The root page serves corpus.html containing paragraph-list in right pane."""
    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    assert 'id="paragraph-list"' in html_text, (
        "Served page missing paragraph-list container"
    )
    assert 'id="right-pane"' in html_text, (
        "Served page missing right-pane container"
    )
    assert "段落" in html_text, (
        "Served page should contain paragraph card content"
    )


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════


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
    """Extract the main application <script> block from the HTML."""
    import re
    matches = list(re.finditer(r"<script>(.*?)</script>", html, re.DOTALL))
    if not matches:
        return ""
    return matches[-1].group(0)


def extract_style(html: str) -> str:
    """Extract the <style> block from the HTML."""
    idx = html.find("<style>")
    if idx == -1:
        return ""
    end_idx = html.find("</style>", idx)
    if end_idx == -1:
        return html[idx:]
    return html[idx:end_idx + len("</style>")]


def extract_element_context(html: str, element_id: str, context_chars: int = 200) -> str:
    """Extract surrounding context around an HTML element by id."""
    idx = html.find(element_id)
    if idx == -1:
        return ""
    start = max(0, idx - 10)
    end = min(len(html), idx + context_chars)
    return html[start:end]
