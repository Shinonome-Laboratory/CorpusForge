"""Tests for 14-text-edit-and-draft.

Tests text editing and localStorage draft:
- Sentence entries have contenteditable="true"
- Blue inner glow (box-shadow: inset) on focus
- 500ms debounce writes draft to localStorage
- Draft auto-detected on page load with restore/discard prompt
- Video switch saves current draft, loads new video draft
- Save success deletes localStorage draft key
"""

import re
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
# 1. Sentence entries are contenteditable in renderParagraphCard
# ═══════════════════════════════════════════════════════════════


def test_sentence_entry_has_contenteditable_true(html):
    """Sentence entry text spans inside paragraph cards have contenteditable=true.

    The renderParagraphCard function must set contenteditable on the text span
    within each sentence-entry div.
    """
    body = _get_render_paragraph_card_body(html)
    assert body, "renderParagraphCard function body must exist"
    # The function must set contenteditable on sentence text element
    has_ce = (
        "contenteditable" in body.lower()
        or "contentEditable" in body
    )
    assert has_ce, (
        "renderParagraphCard must set contenteditable=true on sentence text spans. "
        "Currently the text span only has className/classList, no contenteditable."
    )


def test_sentence_entry_has_sentence_id_attribute(html):
    """Sentence entries carry a data attribute for sentence ID for draft tracking."""
    body = _get_render_paragraph_card_body(html)
    assert body, "renderParagraphCard function body must exist"
    # Sentence entries should reference s.id or s.sentence_index for draft serialization
    has_sid = (
        "s.id" in body
        or "sentence_index" in body
        or "data-sid" in body
        or "data-sentence" in body
    )
    assert has_sid, (
        "Sentence entries must reference sentence ID for draft serialization"
    )


# ═══════════════════════════════════════════════════════════════
# 2. Focus style for sentence entries
# ═══════════════════════════════════════════════════════════════


def test_editable_css_focus_style_defined(html):
    """CSS defines focus style for editable sentence entries with blue inner glow.

    Must use box-shadow: inset with blue/accent color tones, and remove default outline.
    """
    css = extract_style(html)
    # Check for focus style with inset box-shadow
    has_focus_glow = (
        "inset" in css
        and "box-shadow" in css
        and ("focus" in css.lower())
    )
    assert has_focus_glow, (
        "CSS must define focus style with blue inner glow (box-shadow: inset) "
        "on editable elements."
    )


def test_editable_focus_has_no_outline(html):
    """Editable elements on focus have outline:none to avoid default browser ring."""
    css = extract_style(html)
    has_no_outline = "outline: none" in css or "outline:none" in css
    assert has_no_outline, (
        "Editable focus style must set outline: none"
    )


# ═══════════════════════════════════════════════════════════════
# 3. Debounce 500ms → localStorage draft (dynamic video_id)
# ═══════════════════════════════════════════════════════════════


def test_js_has_debounce_logic_for_draft(html):
    """JS has debounce logic (setTimeout/clearTimeout) for draft saving.

    The input event handler uses a 500ms debounce before writing to localStorage.
    """
    js = extract_script(html)
    has_debounce = (
        "setTimeout" in js
        and "clearTimeout" in js
    )
    assert has_debounce, (
        "JS must use setTimeout/clearTimeout debounce for draft saving"
    )


def test_draft_key_constructed_from_selected_video_id(html):
    """Draft localStorage key is built dynamically from workbenchSelectedVideoId.

    The key pattern must be: 'draft_video_' + workbenchSelectedVideoId,
    NOT hardcoded to a single number.
    """
    js = extract_script(html)
    # The draft key MUST use the selected video ID, not a literal like 'draft_video_1'
    # Check that draft_video_ appears near workbenchSelectedVideoId
    has_dynamic = (
        "workbenchSelectedVideoId" in js
        and "draft_video_" in js
    )
    assert has_dynamic, (
        "Draft localStorage key must use workbenchSelectedVideoId dynamically, "
        "e.g. 'draft_video_' + workbenchSelectedVideoId"
    )
    # Verify NO hardcoded single-video draft key (except possibly in comments)
    # The current code uses 'draft_video_1' which is wrong for multi-video
    js_without_comments = re.sub(r'//.*', '', js)
    hardcoded = "draft_video_1" in js_without_comments or "draft_video_2" in js_without_comments
    # Allow if it's part of a template string construction
    if hardcoded:
        # Check if it appears as part of a dynamic construction
        dynamic_pattern = re.search(
            r'draft_video_\s*[+]\s*workbenchSelectedVideoId',
            js
        )
        assert dynamic_pattern, (
            "Draft key must NOT be hardcoded. Found literal 'draft_video_1'. "
            "Use workbenchSelectedVideoId to construct the key dynamically."
        )


def test_draft_stores_paragraph_sentence_structure(html):
    """Draft JSON stores paragraph+sentence structure with id + modified text."""
    js = extract_script(html)
    has_serialize = (
        "JSON.stringify" in js
        and ("paragraph" in js.lower() or "sentence" in js.lower())
    )
    assert has_serialize, (
        "Draft must JSON-serialize paragraph+sentence structure with IDs"
    )


# ═══════════════════════════════════════════════════════════════
# 4. Draft detection and restore on page load
# ═══════════════════════════════════════════════════════════════


def test_draft_detection_on_load(html):
    """JS checks localStorage for draft on page load / video load."""
    js = extract_script(html)
    has_draft_check = (
        "localStorage.getItem" in js
        and "draft" in js.lower()
    )
    assert has_draft_check, (
        "JS must check localStorage for drafts on load"
    )


def test_draft_prompt_shows_on_detect(html):
    """When draft is detected, a prompt/confirm/toast asks to restore or discard.

    This may use confirm(), showToast(), or a custom modal. The prompt must be
    in the draft detection/restore code path, not elsewhere.
    """
    js = extract_script(html)
    # Find the draft detection code block (the IIFE or function that calls getItem)
    draft_block = _get_draft_restore_block(js)
    assert draft_block, "Must have a draft detection/restore code block"
    # The draft detection block must contain a user-visible prompt
    has_prompt = (
        "confirm(" in draft_block
        or "showToast(" in draft_block
        or "草稿" in draft_block
    )
    assert has_prompt, (
        "Draft detection code path must trigger a user prompt (confirm/showToast) "
        "to restore or discard. Currently it only console.logs silently."
    )


def test_draft_restore_populates_sentence_text(html):
    """When draft is restored, parsed JSON text populates the matching sentence entries."""
    js = extract_script(html)
    has_restore_logic = (
        "JSON.parse" in js
        and ("innerText" in js or "textContent" in js)
        and "draft" in js.lower()
    )
    assert has_restore_logic, (
        "Draft restore must parse JSON and set innerText/textContent on elements"
    )


# ═══════════════════════════════════════════════════════════════
# 5. Draft save on video switch
# ═══════════════════════════════════════════════════════════════


def test_video_switch_saves_current_draft(html):
    """Switching video saves the current video's draft before loading the new one.

    The video item click handler or loadWorkbenchParagraphs must trigger draft save
    when workbenchSelectedVideoId changes.
    """
    js = extract_script(html)
    # Find the video item click handler (the addEventListener('click') on video items)
    video_click_block = _get_video_click_handler(js)
    assert video_click_block, "Must have a video item click handler"
    # The video click handler should call a draft save function or reference draft
    has_save_before_switch = (
        "saveDraft" in video_click_block
        or "draft" in video_click_block.lower()
        or "localStorage.setItem" in video_click_block
    )
    assert has_save_before_switch, (
        "Video switch click handler must save current draft before loading new video. "
        "It should call saveDraft() or setItem before loadWorkbenchParagraphs."
    )


# ═══════════════════════════════════════════════════════════════
# 6. Save success deletes localStorage draft key
# ═══════════════════════════════════════════════════════════════


def test_save_success_removes_draft(html):
    """On save success, the corresponding localStorage draft key is deleted."""
    js = extract_script(html)
    has_remove = "localStorage.removeItem" in js or "removeItem" in js
    assert has_remove, (
        "Save success must call localStorage.removeItem to delete draft"
    )


# ═══════════════════════════════════════════════════════════════
# 7. Integration: page serves with editable sentences
# ═══════════════════════════════════════════════════════════════


def test_page_serves_with_draft_js(client):
    """The served page contains JS with draft/editing logic."""
    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    assert "draft" in html_text.lower(), (
        "Served page must contain draft-related JavaScript"
    )
    assert "contenteditable" in html_text.lower() or "contentEditable" in html_text, (
        "Served page must reference contenteditable for sentence editing"
    )


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════


def extract_script(html: str) -> str:
    """Extract the main application <script> block from the HTML."""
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


def _get_render_paragraph_card_body(html_str: str) -> str:
    """Extract the body of the renderParagraphCard function."""
    js = extract_script(html_str)
    return _extract_function_body(js, "renderParagraphCard")


def _get_draft_restore_block(js: str) -> str:
    """Extract the draft detection/restore code block.

    This is the loadDraft function that reads localStorage draft and restores it.
    """
    # Find the loadDraft function
    return _extract_function_body(js, "loadDraft")


def _get_video_click_handler(js: str) -> str:
    """Extract the video item click event handler.

    This is the addEventListener('click', ...) on workbench .video-item elements.
    We look for the handler that contains both item.addEventListener('click')
    and saveDraft / workbenchSelectedVideoId to distinguish from the dashboard.
    """
    # Find the workbench video click handler: the one that references
    # workbenchSelectedVideoId (NOT dashboardSelectedVideoId).
    m = re.search(
        r"item\.addEventListener\s*\(\s*['\"]click['\"]\s*,[\s\S]*?workbenchSelectedVideoId",
        js
    )
    if not m:
        # Fallback: generic video-item click handler
        m = re.search(
            r"item\.addEventListener\s*\(\s*['\"]click['\"]",
            js
        )
    if not m:
        return ""
    start = max(0, m.start() - 200)
    end = min(len(js), m.end() + 800)
    return js[start:end]


def _extract_function_body(js: str, func_name: str) -> str:
    """Extract the body of a named function by counting braces."""
    m = re.search(
        r'function\s+' + re.escape(func_name) + r'\s*\([^)]*\)\s*\{',
        js
    )
    if not m:
        return ""
    start = m.start()
    # Find matching closing brace
    depth = 0
    i = m.end() - 1  # at the opening {
    for i in range(i, len(js)):
        if js[i] == '{':
            depth += 1
        elif js[i] == '}':
            depth -= 1
            if depth == 0:
                return js[start:i + 1]
    return ""
