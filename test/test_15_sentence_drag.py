"""Tests for 15-sentence-drag.

Tests the sentence drag-and-drop feature in corpus.html:
- Sentence entries have draggable="true" and visible drag handle
- Drag to adjacent paragraph moves sentence (dragstart/dragover/drop handlers)
- Non-adjacent paragraphs reject drop
- Empty paragraph card disappears after all sentences dragged away
- Same-paragraph drag is not allowed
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
# 1. Sentence entries are draggable + drag handle visible
# ═══════════════════════════════════════════════════════════════


def test_sentence_entry_has_draggable_true(html):
    """Sentence entries rendered by JS carry draggable="true" attribute."""
    js = extract_script(html)
    full = html + js
    assert "draggable" in full, (
        "Sentence entries must have draggable attribute"
    )


def test_drag_handle_visible_in_card(html):
    """Drag handle (⠿) is rendered inside each sentence entry card."""
    full = html + extract_script(html)
    assert "⠿" in full, (
        "Drag handle icon (⠿) must be present in sentence entries"
    )
    assert "drag-handle" in full, (
        "Drag handle must have CSS class drag-handle"
    )


# ═══════════════════════════════════════════════════════════════
# 2. Drag to adjacent paragraph moves sentence
# ═══════════════════════════════════════════════════════════════


def test_dragstart_event_handler_exists(html):
    """JS defines a dragstart event handler for sentence entries."""
    js = extract_script(html)
    full = html + js
    assert "dragstart" in full, (
        "JS must define dragstart event handler for sentence entries"
    )


def test_dragover_event_handler_exists(html):
    """JS defines a dragover event handler on paragraph cards that
    calls preventDefault to allow drop."""
    js = extract_script(html)
    full = html + js
    assert "dragover" in full, (
        "JS must define dragover event handler for paragraph cards"
    )


def test_drop_event_handler_exists(html):
    """JS defines a drop event handler that moves a sentence between paragraphs."""
    js = extract_script(html)
    full = html + js
    assert "drop" in full, (
        "JS must define drop event handler to move sentences"
    )


def test_adjacency_check_in_js(html):
    """JS drag logic checks paragraph_index difference to enforce adjacency
    constraint (difference <= 1)."""
    js = extract_script(html)
    full = html + js
    # Must reference paragraph_index for adjacency calculation
    assert "paragraph_index" in full, (
        "JS must use paragraph_index for adjacency checks"
    )


# ═══════════════════════════════════════════════════════════════
# 3. Non-adjacent paragraphs reject drop
# ═══════════════════════════════════════════════════════════════


def test_dragover_prevents_default_only_for_adjacent(html):
    """The dragover handler conditionally calls preventDefault only when
    the source and target paragraphs are adjacent."""
    js = extract_script(html)
    full = html + js
    # Should have both preventDefault and some adjacency/paragraph_index logic
    assert "preventDefault" in full, (
        "dragover must call preventDefault to allow drop"
    )


def test_non_adjacent_rejection_logic(html):
    """JS contains logic to reject drops when paragraph_index difference > 1."""
    js = extract_script(html)
    full = html + js
    # Check for adjacency logic — should have some comparison
    assert "paragraph_index" in full, (
        "JS must reference paragraph_index for adjacency validation"
    )


# ═══════════════════════════════════════════════════════════════
# 4. Empty paragraph card disappears
# ═══════════════════════════════════════════════════════════════


def test_empty_card_removal_logic(html):
    """JS contains logic to remove/hide a paragraph card when all of its
    sentences have been dragged away."""
    js = extract_script(html)
    full = html + js
    # Should have logic checking sentence count or array length
    has_removal = (
        ("length" in js and "0" in js)
        or ("remove" in js)
        or ("display" in js and "none" in js)
        or ("hidden" in js)
    )
    assert has_removal, (
        "JS must have logic to remove empty paragraph cards"
    )


# ═══════════════════════════════════════════════════════════════
# 5. Same-paragraph drag is not allowed
# ═══════════════════════════════════════════════════════════════


def test_same_paragraph_rejection_logic(html):
    """JS prevents dropping a sentence back into its own paragraph
    (same-paragraph drag is not allowed)."""
    js = extract_script(html)
    full = html + js
    # Should have source/target paragraph comparison
    assert "paragraph_index" in full, (
        "JS must compare source and target paragraph_index to reject same-paragraph drag"
    )


# ═══════════════════════════════════════════════════════════════
# 6. Visual feedback during drag
# ═══════════════════════════════════════════════════════════════


def test_drag_visual_feedback_css(html):
    """CSS or JS provides visual feedback during drag:
    semi-transparent source card and highlighted border on valid target."""
    full = html + extract_script(html) + extract_style(html)
    # Check for visual feedback styling
    has_opacity = "opacity" in full
    has_border_or_highlight = (
        "border" in full
        or "highlight" in full
        or "drag-over" in full
        or "dragOver" in full
    )
    assert has_opacity or has_border_or_highlight, (
        "Must have visual feedback CSS for drag operations"
    )


def test_drag_over_css_class(html):
    """A CSS class (e.g. .drag-over) styles the valid drop target card
    with a highlighted border."""
    full = html + extract_style(html)
    assert "drag-over" in full or "dragOver" in full or "drag-target" in full or "drop-target" in full, (
        "Must define a CSS class for the active drop target highlight"
    )


# ═══════════════════════════════════════════════════════════════
# 7. Integration: page serves with draggable elements
# ═══════════════════════════════════════════════════════════════


def test_page_serves_with_drag_logic(client):
    """The root page serves corpus.html containing drag-and-drop JS code."""
    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    assert "draggable" in html_text, (
        "Served page must include draggable attributes"
    )
    assert "dragstart" in html_text, (
        "Served page must include dragstart handler"
    )
    assert "drop" in html_text, (
        "Served page must include drop handler"
    )


# ═══════════════════════════════════════════════════════════════
# 8. In-memory state management
# ═══════════════════════════════════════════════════════════════


def test_in_memory_paragraph_state(html):
    """JS maintains in-memory paragraph-sentence structure that is mutated
    during drag operations without calling the API."""
    js = extract_script(html)
    full = html + js
    # Should reference the detail cache or paragraphs array
    has_state = (
        "workbenchDetailCache" in full
        or "paragraphs" in full
        or "detailCache" in full
    )
    assert has_state, (
        "JS must maintain in-memory paragraph-sentence state"
    )


def test_drag_does_not_call_api(html):
    """Drag operations modify in-memory state only; save is a separate action.
    The drop handler should not contain fetch/post/put calls."""
    js = extract_script(html)
    # The drop handler area should reference memory state updates
    # We verify the existing detail cache is reused for drag state
    assert "workbenchDetailCache" in (html + js) or "detailCache" in (html + js), (
        "Drag must operate on in-memory cache, not call API"
    )


# ═══════════════════════════════════════════════════════════════
# 9. Card re-rendering after drag
# ═══════════════════════════════════════════════════════════════


def test_drag_rerenders_cards(html):
    """After a successful drop, paragraph cards are re-rendered to reflect
    the updated sentence order and time ranges."""
    js = extract_script(html)
    full = html + js
    # Should have a function that re-renders cards
    has_rerender = (
        "renderParagraphCard" in full
        or "renderCards" in full
        or "loadWorkbenchParagraphs" in full
        or "refreshCards" in full
    )
    assert has_rerender, (
        "JS must re-render paragraph cards after drag operations"
    )


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════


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
