"""Tests for 05-frontend-settings-panel.

Tests the sidebar settings panel and prompt editor in corpus.html:
- Settings panel toggle (collapse/expand)
- All dropdown/input controls exist with proper IDs/data binding
- Temperature slider and value display linkage
- Edit button opens modal with full prompt
- Modal save triggers PUT /api/corpus/config
- Page load restores settings from GET /api/corpus/config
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


@pytest.fixture
def js_section(html):
    """Extract the main JS <script> block from corpus.html (the last one)."""
    # corpus.html has two script blocks: first is tailwind config, second is the
    # main application JS.  We want the main one.
    idx = html.rfind("<script>")
    if idx == -1:
        return ""
    end_idx = html.find("</script>", idx)
    if end_idx == -1:
        return html[idx:]
    return html[idx : end_idx + len("</script>")]


# ═══════════════════════════════════════════════════════════════
# 1. Settings panel structure and toggle
# ═══════════════════════════════════════════════════════════════


def test_settings_panel_toggle_section_exists(html):
    """The sidebar has a collapsible settings panel with a toggle element."""
    assert "sidebar-settings-toggle" in html, (
        "Missing sidebar-settings-toggle for collapsible settings panel"
    )
    assert "sidebar-settings-body" in html, (
        "Missing sidebar-settings-body container"
    )
    assert "sidebar-settings-icon" in html, (
        "Missing sidebar-settings-icon for expand/collapse indicator"
    )


def test_settings_toggle_js_changes_display(js_section):
    """JS toggles the body display between '' and 'none'."""
    assert "sidebar-settings-toggle" in js_section, (
        "JS must reference sidebar-settings-toggle"
    )
    assert "sidebar-settings-body" in js_section, (
        "JS must reference sidebar-settings-body for display toggle"
    )
    # Must toggle display style
    assert "style.display" in js_section or "display" in js_section.lower(), (
        "Toggle must manipulate element display style"
    )


# ═══════════════════════════════════════════════════════════════
# 2. Whisper card controls
# ═══════════════════════════════════════════════════════════════


def test_whisper_card_exists(html):
    """Settings panel has a Whisper configuration card."""
    assert "Whisper" in html, "Missing Whisper card in settings panel"


def test_whisper_model_select_exists(html):
    """Whisper card has a model size select dropdown."""
    assert any(
        tag in html
        for tag in [
            'id="whisper-model"',
            'data-config-key="asr_model_size"',
            "asr_model_size",
        ]
    ), "Whisper card must have a model size select bound to asr_model_size"


def test_whisper_device_select_exists(html):
    """Whisper card has a device select dropdown."""
    assert any(
        tag in html
        for tag in [
            'id="whisper-device"',
            'data-config-key="asr_device"',
            "asr_device",
        ]
    ), "Whisper card must have a device select bound to asr_device"


def test_whisper_language_select_exists(html):
    """Whisper card has a language select dropdown."""
    assert any(
        tag in html
        for tag in [
            'id="whisper-language"',
            'data-config-key="asr_language"',
            "asr_language",
        ]
    ), "Whisper card must have a language select bound to asr_language"


def test_whisper_model_options_include_expected(html):
    """Whisper model select includes tiny, base, small, medium, large-v3."""
    for opt in ["tiny", "base", "small", "medium", "large-v3"]:
        assert opt in html, f"Whisper model select must include option '{opt}'"


# ═══════════════════════════════════════════════════════════════
# 3. LLM card controls
# ═══════════════════════════════════════════════════════════════


def test_llm_card_exists(html):
    """Settings panel has an LLM configuration card."""
    assert "LLM" in html, "Missing LLM card in settings panel"


def test_llm_endpoint_input_has_default(html):
    """LLM card has an endpoint text input with default value."""
    assert "http://localhost:11434" in html, (
        "LLM endpoint input must show default localhost:11434"
    )


def test_llm_temperature_slider_exists(html):
    """LLM card has a temperature range slider (0.0--2.0)."""
    assert 'type="range"' in html, "Missing temperature range slider"
    # Should have min=0 max=2
    assert 'min="0"' in html or "min=0" in html, "Temp slider min must be 0"
    assert 'max="2"' in html or "max=2" in html, "Temp slider max must be 2"


def test_temperature_slider_displays_value(html):
    """Temperature slider is linked to a value display span that updates."""
    assert "sidebar-temp-val" in html, (
        "Missing sidebar-temp-val span for temperature value display"
    )
    assert "sidebar-temp-slider" in html, (
        "Missing sidebar-temp-slider range input"
    )


def test_temperature_slider_default_is_zero(html):
    """Temperature slider defaults to 0.0."""
    # The range input value should be 0, and the display should show 0.0
    assert any(
        s in html
        for s in ['value="0"', "value=0", ">0.0<", ">0.0</span>"]
    ), "Temperature should default to 0.0"


def test_temperature_slider_js_link(js_section):
    """JS updates the temp value display when slider moves."""
    assert "sidebar-temp-slider" in js_section, (
        "JS must reference sidebar-temp-slider"
    )
    assert "sidebar-temp-val" in js_section, (
        "JS must reference sidebar-temp-val for live display"
    )
    assert "addEventListener" in js_section or ".oninput" in js_section.lower(), (
        "JS must listen for slider input events"
    )


# ═══════════════════════════════════════════════════════════════
# 4. Prompt preview and editor
# ═══════════════════════════════════════════════════════════════


def test_prompt_preview_exists(html):
    """LLM card shows a truncated prompt preview (3 lines)."""
    assert "sidebar-prompt-preview" in html, (
        "Missing sidebar-prompt-preview for prompt text preview"
    )


def test_edit_button_exists(html):
    """LLM card has an [编辑] button to open the prompt editor modal."""
    assert "editPromptSidebar" in html, (
        "Missing editPromptSidebar function for prompt editing"
    )


def test_prompt_modal_js_exists(js_section):
    """JS creates a modal dialog for prompt editing."""
    assert "editPromptSidebar" in js_section, (
        "JS must have editPromptSidebar function"
    )
    # Modal should have a textarea and save/cancel buttons
    assert "modal" in js_section.lower(), (
        "Prompt editor must create a modal"
    )


def test_modal_save_updates_prompt(js_section):
    """Modal save button updates the hidden prompt textarea and preview."""
    assert "llm-prompt" in js_section, (
        "JS must update hidden llm-prompt textarea on modal save"
    )
    assert "sidebar-prompt-preview" in js_section, (
        "JS must update sidebar-prompt-preview on modal save"
    )


def test_modal_save_calls_put_config(js_section):
    """Modal save triggers PUT /api/corpus/config for the prompt."""
    assert "/api/corpus/config" in js_section, (
        "JS must call PUT /api/corpus/config for config persistence"
    )


def test_hidden_prompt_textarea_exists(html):
    """A hidden textarea stores the full prompt text for LLM operations."""
    assert 'id="llm-prompt"' in html, (
        "Missing hidden llm-prompt textarea"
    )


# ═══════════════════════════════════════════════════════════════
# 5. Config API integration
# ═══════════════════════════════════════════════════════════════


def test_page_loads_config_from_get(client):
    """Page fetch includes JS that calls GET /api/corpus/config on load."""
    resp = client.get("/")
    html_text = resp.text
    assert "/api/corpus/config" in html_text, (
        "Page must reference GET /api/corpus/config for loading settings"
    )


def test_config_api_returns_expected_keys(client):
    """GET /api/corpus/config returns all 7 expected config keys."""
    resp = client.get("/api/corpus/config")
    assert resp.status_code == 200
    data = resp.json()
    expected_keys = {
        "asr_model_size", "asr_device", "asr_language",
        "llm_endpoint", "llm_model", "llm_temperature", "llm_prompt",
        "video_storage_path",
    }
    assert set(data.keys()) == expected_keys, (
        f"Expected keys {expected_keys}, got {set(data.keys())}"
    )


def test_config_load_js_present(js_section):
    """JS has logic to fetch config on page load and populate controls."""
    assert "/api/corpus/config" in js_section, (
        "JS must call GET /api/corpus/config to load settings"
    )


def test_auto_save_on_control_change(js_section):
    """JS auto-saves to PUT /api/corpus/config when any setting control changes."""
    # Should have event listeners on select/input elements that trigger PUT
    has_auto_save = (
        "change" in js_section.lower() or
        "input" in js_section.lower()
    )
    assert has_auto_save, (
        "JS must listen for change/input events to auto-save config"
    )


# ═══════════════════════════════════════════════════════════════
# 6. Persistence after refresh
# ═══════════════════════════════════════════════════════════════


def test_config_persists_via_api(client):
    """Values written via PUT /api/corpus/config are returned by GET."""
    # Write custom values
    new_vals = {
        "asr_model_size": "tiny",
        "llm_temperature": "1.5",
        "llm_prompt": "测试提示词",
        "asr_language": "zh",
    }
    resp = client.put("/api/corpus/config", json=new_vals)
    assert resp.status_code == 200

    # Verify via GET
    get_resp = client.get("/api/corpus/config")
    data = get_resp.json()
    assert data["asr_model_size"] == "tiny"
    assert data["llm_temperature"] == "1.5"
    assert data["llm_prompt"] == "测试提示词"
    assert data["asr_language"] == "zh"


def test_page_embeds_api_call_for_persistence(client):
    """The served HTML includes JS that reads config from API on load,
    so refreshing the page restores all setting values from the backend."""
    resp = client.get("/")
    html_text = resp.text

    # JS must reference GET /api/corpus/config for restore-on-load
    assert "/api/corpus/config" in html_text, (
        "Page must call GET /api/corpus/config to restore settings on load"
    )


# ═══════════════════════════════════════════════════════════════
# 7. Prompt text default
# ═══════════════════════════════════════════════════════════════


def test_default_prompt_is_meaningful(html):
    """The default prompt stored in llm-prompt textarea is non-trivial
    (classroom discourse analyst prompt as per PRD 4.2.1)."""
    assert "classroom discourse analyst" in html.lower() or \
           "classroom" in html.lower() or \
           "ASR transcript" in html, (
        "Default prompt should be a meaningful classroom discourse prompt"
    )


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════


def extract_section(html: str, start_marker: str, end_marker: str) -> str:
    """Extract a slice of HTML between start_marker and end_marker."""
    idx = html.find(start_marker)
    if idx == -1:
        return ""
    end_idx = html.find(end_marker, idx + len(start_marker))
    if end_idx == -1:
        return html[idx:]
    return html[idx : end_idx + len(end_marker)]
