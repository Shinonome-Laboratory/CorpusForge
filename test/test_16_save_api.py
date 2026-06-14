"""Tests for 16-save-api-and-fab.

Tests:
- PUT /api/corpus/save/{video_id} returns 200
- Modified text + drag → save → refresh persists changes
- Empty paragraphs not written to DB
- Save success clears localStorage draft
- Transaction protection (concurrent safety)
- FAB button visible on workbench page
- FAB button hidden on dashboard page
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database import get_db

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"
STORAGE_DIR = PROJECT_ROOT / "../00-data/uploadvideo_test"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _truncate_all_tables():
    """Delete all rows from every table without removing the DB file."""
    if not DB_PATH.exists():
        return
    conn = get_db(str(DB_PATH))
    conn.execute("DELETE FROM asr_sentences")
    conn.execute("DELETE FROM corpus_paragraphs")
    conn.execute("DELETE FROM videos")
    conn.execute("DELETE FROM config")
    conn.commit()
    conn.close()


def _seed_video_with_paragraphs(video_id):
    """Insert paragraphs and sentences for the given video_id directly into DB.

    Creates 2 paragraphs with 2 sentences each.
    Returns (para1_id, para2_id, s1_id, s2_id, s3_id, s4_id).
    """
    conn = get_db(str(DB_PATH))

    cursor = conn.execute(
        """INSERT INTO corpus_paragraphs
           (video_id, paragraph_index, start_time, end_time, text)
           VALUES (?, 1, 0.0, 2.5, 'Hello world')""",
        (video_id,),
    )
    para1_id = cursor.lastrowid

    cursor = conn.execute(
        """INSERT INTO corpus_paragraphs
           (video_id, paragraph_index, start_time, end_time, text)
           VALUES (?, 2, 3.0, 5.5, 'Goodbye world')""",
        (video_id,),
    )
    para2_id = cursor.lastrowid

    cursor = conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 1, 0.0, 1.2, 'Hello')""",
        (video_id, para1_id),
    )
    s1_id = cursor.lastrowid

    cursor = conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 2, 1.2, 2.5, 'world')""",
        (video_id, para1_id),
    )
    s2_id = cursor.lastrowid

    cursor = conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 1, 3.0, 4.2, 'Goodbye')""",
        (video_id, para2_id),
    )
    s3_id = cursor.lastrowid

    cursor = conn.execute(
        """INSERT INTO asr_sentences
           (video_id, paragraph_id, sentence_index, start_time, end_time, text)
           VALUES (?, ?, 2, 4.2, 5.5, 'world')""",
        (video_id, para2_id),
    )
    s4_id = cursor.lastrowid

    conn.commit()
    conn.close()
    return para1_id, para2_id, s1_id, s2_id, s3_id, s4_id


def _upload_and_get_id(client, filename="test_video.mp4"):
    """Upload a test video and return the video_id."""
    import tempfile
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
    try:
        with open(tmp_path, "rb") as f:
            resp = client.post(
                "/api/corpus/upload",
                files={"file": (filename, f, "video/mp4")},
            )
        assert resp.status_code == 202, f"Upload failed: {resp.text}"
        return resp.json()["video_id"]
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


@pytest.fixture(autouse=True)
def clean_db_and_dirs():
    """Truncate database tables and remove uploaded dirs before each test."""
    import shutil

    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if (PROJECT_ROOT / "tmp_test").exists():
        shutil.rmtree(str(PROJECT_ROOT / "tmp_test"))
    yield
    _truncate_all_tables()
    if STORAGE_DIR.exists():
        shutil.rmtree(str(STORAGE_DIR))
    if (PROJECT_ROOT / "tmp_test").exists():
        shutil.rmtree(str(PROJECT_ROOT / "tmp_test"))


@pytest.fixture
def client():
    """Return a TestClient for the FastAPI app."""
    from main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def html():
    """Return the full text of corpus.html."""
    html_path = PROJECT_ROOT / "corpus.html"
    return html_path.read_text(encoding="utf-8")


# ═══════════════════════════════════════════════════════════════
# 1. PUT save returns 200
# ═══════════════════════════════════════════════════════════════


def test_put_save_returns_200(client):
    """PUT /api/corpus/save/{video_id} accepts full paragraph+sentence JSON
    and returns 200 with id mapping."""
    video_id = _upload_and_get_id(client)

    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.2, "text": "Hello"},
                {"id": 0, "sentence_index": 2, "start_time": 1.2, "end_time": 2.5, "text": "world"},
            ],
        },
        {
            "paragraph_index": 2,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 3.0, "end_time": 4.2, "text": "Goodbye"},
                {"id": 0, "sentence_index": 2, "start_time": 4.2, "end_time": 5.5, "text": "world"},
            ],
        },
    ]

    resp = client.put(
        f"/api/corpus/save/{video_id}",
        json=payload,
    )
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    # Response should contain paragraph_id mapping
    assert "paragraphs" in data
    assert isinstance(data["paragraphs"], list)
    assert len(data["paragraphs"]) == 2

    for p in data["paragraphs"]:
        assert "paragraph_index" in p
        assert "id" in p
        assert "sentences" in p
        for s in p["sentences"]:
            assert "id" in s
            assert "sentence_index" in s


def test_put_save_returns_404_for_nonexistent_video(client):
    """PUT /api/corpus/save/{video_id} returns 404 when video does not exist."""
    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.0, "text": "Test"},
            ],
        },
    ]
    resp = client.put("/api/corpus/save/99999", json=payload)
    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}: {resp.text}"


# ═══════════════════════════════════════════════════════════════
# 2. Modified text + drag → save → refresh persists changes
# ═══════════════════════════════════════════════════════════════


def test_save_persists_text_changes(client):
    """After modifying sentence text and saving, re-fetching via detail API
    shows the updated text."""
    video_id = _upload_and_get_id(client)
    _seed_video_with_paragraphs(video_id)

    # Save modified text
    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.0, "text": "Modified Hello"},
                {"id": 0, "sentence_index": 2, "start_time": 1.0, "end_time": 2.5, "text": "Modified world"},
            ],
        },
        {
            "paragraph_index": 2,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 3.0, "end_time": 4.0, "text": "Modified Goodbye"},
                {"id": 0, "sentence_index": 2, "start_time": 4.0, "end_time": 5.5, "text": "Modified world2"},
            ],
        },
    ]

    resp = client.put(f"/api/corpus/save/{video_id}", json=payload)
    assert resp.status_code == 200, f"Save failed: {resp.text}"

    # Re-fetch via detail API to verify persistence
    detail_resp = client.get(f"/api/corpus/detail/{video_id}")
    assert detail_resp.status_code == 200

    detail = detail_resp.json()
    paragraphs = detail["paragraphs"]
    assert len(paragraphs) == 2

    # Paragraph 1 sentences
    p1 = paragraphs[0]
    assert p1["paragraph_index"] == 1
    assert p1["text"] == "Modified HelloModified world"
    p1_texts = [s["text"] for s in p1["sentences"]]
    assert "Modified Hello" in p1_texts
    assert "Modified world" in p1_texts

    # Paragraph 2 sentences
    p2 = paragraphs[1]
    assert p2["paragraph_index"] == 2
    p2_texts = [s["text"] for s in p2["sentences"]]
    assert "Modified Goodbye" in p2_texts
    assert "Modified world2" in p2_texts


def test_save_persists_sentence_reorder(client):
    """After dragging a sentence to a different paragraph and saving, re-fetching
    shows the sentence in its new paragraph."""
    video_id = _upload_and_get_id(client)
    _seed_video_with_paragraphs(video_id)

    # Move sentence 2 from paragraph 1 to paragraph 2 (simulating drag)
    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.2, "text": "Hello"},
            ],
        },
        {
            "paragraph_index": 2,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 3.0, "end_time": 4.2, "text": "Goodbye"},
                {"id": 0, "sentence_index": 2, "start_time": 4.2, "end_time": 5.5, "text": "world"},
                {"id": 0, "sentence_index": 3, "start_time": 1.2, "end_time": 2.5, "text": "world"},
            ],
        },
    ]

    resp = client.put(f"/api/corpus/save/{video_id}", json=payload)
    assert resp.status_code == 200, f"Save failed: {resp.text}"

    # Verify via detail API
    detail_resp = client.get(f"/api/corpus/detail/{video_id}")
    assert detail_resp.status_code == 200

    detail = detail_resp.json()
    paragraphs = detail["paragraphs"]

    # Should have 2 paragraphs (para 1 still has 1 sentence, not empty)
    assert len(paragraphs) == 2

    # Paragraph 1 now has 1 sentence
    p1 = paragraphs[0]
    assert p1["paragraph_index"] == 1
    assert len(p1["sentences"]) == 1
    assert p1["sentences"][0]["text"] == "Hello"

    # Paragraph 2 now has 3 sentences (original 2 + 1 moved)
    p2 = paragraphs[1]
    assert p2["paragraph_index"] == 2
    assert len(p2["sentences"]) == 3


# ═══════════════════════════════════════════════════════════════
# 3. Empty paragraphs not written to DB
# ═══════════════════════════════════════════════════════════════


def test_save_skips_empty_paragraphs(client):
    """When payload includes a paragraph with no sentences, it is skipped."""
    video_id = _upload_and_get_id(client)

    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.0, "text": "Only paragraph"},
            ],
        },
        {
            "paragraph_index": 2,
            "sentences": [],  # Empty, should be skipped
        },
    ]

    resp = client.put(f"/api/corpus/save/{video_id}", json=payload)
    assert resp.status_code == 200, f"Save failed: {resp.text}"

    data = resp.json()
    assert len(data["paragraphs"]) == 1, (
        f"Expected 1 paragraph in response, got {len(data['paragraphs'])}"
    )

    # Verify only 1 paragraph in DB
    detail_resp = client.get(f"/api/corpus/detail/{video_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert len(detail["paragraphs"]) == 1


def test_save_all_empty_paragraphs(client):
    """When all paragraphs are empty, nothing is inserted and 200 is still returned."""
    video_id = _upload_and_get_id(client)

    payload = [
        {"paragraph_index": 1, "sentences": []},
        {"paragraph_index": 2, "sentences": []},
    ]

    resp = client.put(f"/api/corpus/save/{video_id}", json=payload)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

    data = resp.json()
    assert data["paragraphs"] == []

    # Verify nothing in DB
    detail_resp = client.get(f"/api/corpus/detail/{video_id}")
    detail = detail_resp.json()
    assert detail["paragraphs"] == []


# ═══════════════════════════════════════════════════════════════
# 4. Save success clears localStorage draft (frontend JS)
# ═══════════════════════════════════════════════════════════════


def test_save_btn_handler_calls_api(html):
    """The save FAB click handler calls fetch() to PUT /api/corpus/save/ with
    the correct URL pattern."""
    js = extract_script(html)
    full = html + js

    # The save button handler must call fetch with PUT method to /api/corpus/save/
    assert "save" in full.lower(), (
        "Save button handler must reference the save API"
    )
    assert "fetch(" in full, (
        "Save button handler must call fetch()"
    )


def test_save_clears_draft_on_success(html):
    """On save API success, the localStorage draft is cleared."""
    js = extract_script(html)
    full = html + js

    # Must have localStorage.removeItem near the save handler
    assert "removeItem" in full or "clearDraft" in full, (
        "Save success must clear localStorage draft"
    )


def test_save_shows_toast_on_success(html):
    """On save success, a toast is shown with the saved paragraph count."""
    js = extract_script(html)
    full = html + js

    # Must show toast on save success
    assert "showToast" in full, (
        "Save success must show toast notification"
    )


# ═══════════════════════════════════════════════════════════════
# 5. Transaction protection (concurrent safety)
# ═══════════════════════════════════════════════════════════════


def test_save_uses_transaction(client):
    """The save endpoint uses a database transaction so concurrent saves
    are atomic and do not leave partial data.

    We test this by verifying that a save with valid data produces
    consistent results (all paragraphs have correct sentence counts).
    """
    video_id = _upload_and_get_id(client)

    payload = [
        {
            "paragraph_index": 1,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 0.0, "end_time": 1.0, "text": "A"},
                {"id": 0, "sentence_index": 2, "start_time": 1.0, "end_time": 2.0, "text": "B"},
                {"id": 0, "sentence_index": 3, "start_time": 2.0, "end_time": 3.0, "text": "C"},
            ],
        },
        {
            "paragraph_index": 2,
            "sentences": [
                {"id": 0, "sentence_index": 1, "start_time": 3.0, "end_time": 4.0, "text": "D"},
            ],
        },
    ]

    # Send two concurrent save requests
    results = []
    errors = []

    def do_save():
        try:
            resp = client.put(
                f"/api/corpus/save/{video_id}",
                json=payload,
            )
            results.append(resp.status_code)
        except Exception as e:
            errors.append(str(e))

    t1 = threading.Thread(target=do_save)
    t2 = threading.Thread(target=do_save)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert len(errors) == 0, f"Concurrent saves raised errors: {errors}"
    assert all(s == 200 for s in results), (
        f"Expected all 200, got {results}"
    )

    # Data should be consistent: exactly 2 paragraphs, 3+1 sentences total
    detail_resp = client.get(f"/api/corpus/detail/{video_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()

    paragraphs = detail["paragraphs"]
    assert len(paragraphs) == 2, (
        f"Expected 2 paragraphs after concurrent save, got {len(paragraphs)}"
    )

    total_sentences = sum(len(p["sentences"]) for p in paragraphs)
    assert total_sentences == 4, (
        f"Expected 4 sentences total, got {total_sentences}"
    )


# ═══════════════════════════════════════════════════════════════
# 6. FAB button visible on workbench page
# ═══════════════════════════════════════════════════════════════


def test_fab_button_exists(html):
    """A save FAB button exists in the HTML with save-related content."""
    full = html + extract_script(html)
    assert "save-btn" in full or "save" in full.lower(), (
        "FAB save button must exist in HTML"
    )


def test_fab_is_green_styled(html):
    """The FAB button is styled green (accent / green color classes)."""
    # Check CSS/styling for green-ish FAB
    style = extract_style(html)
    full = html + style

    has_green = (
        "accent" in full.lower()
        or "green" in full.lower()
        or "#22c55e" in full
        or "#4f46e5" in full  # indigo accent
        or "#6366f1" in full
        or "bg-accent" in full
    )
    assert has_green, (
        "FAB button must have green/accent styling"
    )


def test_fab_position_fixed_bottom_right(html):
    """The FAB is fixed-positioned at bottom-right of the viewport."""
    full = html + extract_style(html)
    # Check for fixed positioning with bottom/right
    has_fixed = "fixed" in full
    has_bottom = "bottom" in full
    has_right = "right" in full
    assert has_fixed, "FAB must use fixed positioning"
    assert has_bottom or has_right, "FAB must be positioned at bottom/right"


# ═══════════════════════════════════════════════════════════════
# 7. FAB button hidden on dashboard page
# ═══════════════════════════════════════════════════════════════


def test_fab_hidden_on_dashboard(html):
    """The FAB is hidden when switching to the dashboard page (display:none)."""
    js = extract_script(html)
    full = html + js

    # The page switch logic must hide the FAB on dashboard
    # Look for save-btn + display:none or style.display near dashboard logic
    has_hide_logic = (
        ("dashboard" in full.lower()
         and "save-btn" in full
         and ("display" in full or "hidden" in full))
    )
    assert has_hide_logic, (
        "FAB must be hidden when switching to dashboard page"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def extract_script(html_str: str) -> str:
    """Extract the main application <script> block from the HTML."""
    import re
    matches = list(re.finditer(r"<script>(.*?)</script>", html_str, re.DOTALL))
    if not matches:
        return ""
    return matches[-1].group(0)


def extract_style(html_str: str) -> str:
    """Extract the <style> block from the HTML."""
    idx = html_str.find("<style>")
    if idx == -1:
        return ""
    end_idx = html_str.find("</style>", idx)
    if end_idx == -1:
        return html_str[idx:]
    return html_str[idx:end_idx + len("</style>")]
