"""FastAPI application factory with SQLite lifespan and static HTML serving."""

import asyncio
import json
import os
import queue
import re
import subprocess
import threading
import traceback as tb_module
from contextlib import asynccontextmanager

import httpx

try:
    import whisperx
except ImportError:
    whisperx = None  # Will be mocked in tests

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment]

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None  # type: ignore[assignment]

from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

import mimetypes

from database import CONFIG_DEFAULTS, get_db, init_db

PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("CORPUS_DB_PATH", PROJECT_ROOT / "../00-data/corpus.db"))
HTML_PATH = PROJECT_ROOT / "corpus.html"
DBVIEWER_PATH = PROJECT_ROOT / "db-viewer.html"

# ---------------------------------------------------------------------------
# SSE Log Stream Infrastructure
# ---------------------------------------------------------------------------

# Each connected SSE client gets its own asyncio.Queue; the broadcast helper
# fans out every log event to all subscriber queues so every client sees the
# full stream.
_subscriber_queues: list = []  # list[asyncio.Queue]
_subscriber_lock = threading.Lock()  # protects _subscriber_queues
_event_loop: asyncio.AbstractEventLoop | None = None


def push_sselog(category: str, message: str, video_id: int | None = None) -> None:
    """Thread-safe: broadcast a log event to every connected SSE client.

    May be called from any thread.  When called from outside the event-loop
    thread each ``asyncio.Queue.put`` is scheduled onto the loop via
    ``run_coroutine_threadsafe`` so the queue mutation stays single-threaded.

    ``video_id`` scopes the event to one video so the frontend can keep
    progress bars per-video (and downstream SSE consumers can filter).
    Events without a video context (model loading, GPU unload, teacher ops)
    simply omit the field.
    """
    if _event_loop is None:
        return
    payload = {
        "category": category,
        "message": message,
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    }
    if video_id is not None:
        payload["video_id"] = video_id
    with _subscriber_lock:
        queues_snapshot = list(_subscriber_queues)
    for q in queues_snapshot:
        asyncio.run_coroutine_threadsafe(q.put(payload), _event_loop)


# ---------------------------------------------------------------------------
# Background Worker Framework
# ---------------------------------------------------------------------------

_task_queue = queue.Queue()
_worker_lock = threading.Lock()
_worker_started = False

# Cancel mechanism: set of video_ids that have been requested to stop.
# The worker checks this flag after each subprocess call and aborts early.
_cancel_set: set[int] = set()
_state_lock = threading.Lock()  # protects _cancel_set + per-video state transitions

# ASR model cache — supports both WhisperX and Faster-Whisper.
_whisper_model = None
_whisper_model_config = None
_whisper_engine = None  # "whisperx" or "whisper"

# Embedding model cache — loaded once, reused across videos.
_embedding_model = None
_embedding_model_name = None


def _ensure_worker() -> None:
    """Start the singleton background worker thread exactly once."""
    global _worker_started
    with _worker_lock:
        if not _worker_started:
            t = threading.Thread(target=_worker_loop, daemon=True)
            t.start()
            _worker_started = True


def _get_whisper_model(conn):
    """Load (or reuse cached) ASR model from config.

    Supports two engines via ``asr_engine`` config key:
    - ``"whisperx"`` — WhisperX (VAD + optional word alignment)
    - ``"whisper"``  — Faster-Whisper (streaming, faster startup)

    Returns (model, language, engine) tuple.  The model is cached
    globally and reloaded when config keys change.
    """
    global _whisper_model, _whisper_model_config, _whisper_engine

    def _cfg(key, default):
        row = conn.execute(
            "SELECT value FROM config WHERE key=?", (key,)
        ).fetchone()
        return row["value"] if row else default

    engine = _cfg("asr_engine", "whisperx")
    model_size = _cfg("asr_model_size", "large-v3")
    device = _cfg("asr_device", "cuda")
    language = _cfg("asr_language", "auto")
    config_key = (engine, model_size, device, language)

    if _whisper_model is None or _whisper_model_config != config_key or _whisper_engine != engine:
        if engine == "whisperx":
            if whisperx is None:
                raise RuntimeError("whisperx is not installed")
            import torch as _torch
            if device != "cpu" and not _torch.cuda.is_available():
                device = "cpu"
            compute_type = "int8" if device == "cpu" else "float16"
            vad_options = {
                "vad_onset": 0.2,
                "vad_offset": 0.2,
            }  # min_duration_off is NOT passed here — WhisperX ignores it;
               # use asr_vad_silence via _split_on_word_gaps instead.
            _whisper_model = whisperx.load_model(
                model_size,
                device=device,
                compute_type=compute_type,
                vad_options=vad_options,
                asr_options={
                    "word_timestamps": True,
                    "repetition_penalty": 1.2,
                    "no_repeat_ngram_size": 3,
                },
            )
        else:  # "whisper" — Faster-Whisper
            if WhisperModel is None:
                raise RuntimeError("faster_whisper is not installed")
            import torch as _torch
            if device != "cpu" and not _torch.cuda.is_available():
                device = "cpu"
            num_workers = int(_cfg("asr_num_workers", "1"))
            _whisper_model = WhisperModel(
                model_size, device=device, num_workers=num_workers
            )

        _whisper_model_config = config_key
        _whisper_engine = engine

    return _whisper_model, language, engine


def _get_embedding_model(model_name="paraphrase-multilingual-MiniLM-L12-v2"):
    """Load (or reuse cached) sentence-transformers embedding model.

    Returns None when the package is not installed.
    """
    global _embedding_model, _embedding_model_name
    if (_embedding_model is None or _embedding_model_name != model_name) and SentenceTransformer is not None:
        push_sselog("[LLM]", f"加载 embedding 模型 {model_name}…")
        import io as _io
        from contextlib import redirect_stderr as _redirect_stderr
        with _redirect_stderr(_io.StringIO()):
            _embedding_model = SentenceTransformer(model_name)
            _embedding_model_name = model_name
    return _embedding_model


def _find_break_points(paragraph_sentences: list[dict], model_name=None) -> list[int]:
    """Find natural break points within a paragraph using semantic
    similarity + time gap detection.

    Returns a list of split positions (sentence indices after which
    to split).  An empty list means no splits are needed.

    Falls back gracefully when the embedding model is unavailable.
    """
    if len(paragraph_sentences) < 2:
        return []

    model = _get_embedding_model(model_name or "paraphrase-multilingual-MiniLM-L12-v2")
    if model is None:
        # Fallback: split on gaps > 3 seconds only
        breaks = []
        for i in range(len(paragraph_sentences) - 1):
            gap = paragraph_sentences[i + 1]["start_time"] - paragraph_sentences[i]["end_time"]
            if gap > 3.0:
                breaks.append(i + 1)
        return breaks

    texts = [s["text"] for s in paragraph_sentences]
    embs = model.encode(texts, show_progress_bar=False)  # (N, 384)

    # Cosine similarity for adjacent pairs (vectors are normalised)
    sims = [
        float(embs[i] @ embs[i + 1])
        for i in range(len(embs) - 1)
    ]

    # Break score: (1 - sim) * 0.6 + normalised_gap * 0.4
    scores = []
    for i, sim in enumerate(sims):
        gap = paragraph_sentences[i + 1]["start_time"] - paragraph_sentences[i]["end_time"]
        norm_gap = min(max(gap, 0.0), 3.0) / 3.0
        score = (1.0 - sim) * 0.6 + norm_gap * 0.4
        scores.append(score)

    # Threshold: mean + 0.5σ
    mean_score = sum(scores) / len(scores)
    variance = sum((s - mean_score) ** 2 for s in scores) / len(scores)
    std_score = variance ** 0.5
    threshold = mean_score + 0.5 * std_score

    breaks = [i + 1 for i, s in enumerate(scores) if s >= threshold]
    return breaks


# ---------------------------------------------------------------------------
# CJK-aware word joining
# ---------------------------------------------------------------------------

# Unicode ranges for scripts that do NOT use inter-word spaces.
# When two adjacent characters both fall into these ranges, we suppress
# the space that would otherwise be inserted between separate word tokens.
_CJK_RANGES = [
    (0x4E00, 0x9FFF),    # CJK Unified Ideographs
    (0x3400, 0x4DBF),    # CJK Extension A
    (0x20000, 0x2A6DF),  # CJK Extension B
    (0x2A700, 0x2B73F),  # CJK Extension C
    (0x2B740, 0x2B81F),  # CJK Extension D
    (0x2B820, 0x2CEAF),  # CJK Extension E
    (0x2CEB0, 0x2EBEF),  # CJK Extension F
    (0x30000, 0x3134F),  # CJK Extension G
    (0x31350, 0x323AF),  # CJK Extension H
    (0xF900, 0xFAFF),    # CJK Compatibility Ideographs
    (0x2F800, 0x2FA1F),  # CJK Compatibility Supplement
    (0x3040, 0x309F),    # Hiragana
    (0x30A0, 0x30FF),    # Katakana
    (0x31F0, 0x31FF),    # Katakana Phonetic Extensions
    (0xAC00, 0xD7AF),    # Hangul Syllables
    (0x1100, 0x11FF),    # Hangul Jamo
    (0x3130, 0x318F),    # Hangul Compatibility Jamo
    (0x3000, 0x303F),    # CJK Symbols and Punctuation
    (0xFF00, 0xFFEF),    # Halfwidth and Fullwidth Forms
    (0xFE30, 0xFE4F),    # CJK Compatibility Forms
    (0x2E80, 0x2EFF),    # CJK Radicals Supplement
    (0x3200, 0x32FF),    # Enclosed CJK Letters and Months
    (0x3300, 0x33FF),    # CJK Compatibility
]


def _is_cjk_char(c: str) -> bool:
    """Return True if *c* falls in a script range that doesn't use
    inter-word spaces (Chinese / Japanese / Korean)."""
    cp = ord(c)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def _join_words(words: list[dict]) -> str:
    """Join WhisperX word tokens into a single string, suppressing the
    space between adjacent CJK-family characters.

    WhisperX word alignment returns individual Chinese characters as
    separate "word" tokens.  A naive ``" ".join(...)`` would produce
    ``"A B 的 头 部"`` instead of ``"AB的头部"``.  This function
    detects when both sides of a token boundary are CJK and omits the
    space in that case.
    """
    if not words:
        return ""

    parts: list[str] = []
    for w in words:
        t = w["word"].strip() if isinstance(w, dict) else str(w).strip()
        if not t:
            continue
        if parts:
            prev_last = parts[-1][-1]
            curr_first = t[0]
            # Only insert a space when it's NOT a CJK→CJK adjacency.
            if not (_is_cjk_char(prev_last) and _is_cjk_char(curr_first)):
                parts.append(" ")
        parts.append(t)

    return "".join(parts)


def _split_on_word_gaps(segments, gap_seconds=0.5):
    """Split WhisperX segments on word-level silence gaps.

    WhisperX VAD detects speech regions; within a region the Whisper
    model may produce one long segment.  This scans the word timestamps
    and splits wherever the inter-word gap exceeds *gap_seconds*,
    yielding sentence-length pieces even for continuous monologue.
    """
    if not segments:
        return segments

    result = []
    for seg in segments:
        words = seg.get("words")
        if not words or len(words) < 2:
            result.append(seg)
            continue

        # Group words into sub-segments split on gaps > threshold
        chunk = [words[0]]
        for i in range(len(words) - 1):
            gap = words[i + 1].get("start", 0) - words[i].get("end", 0)
            if gap > gap_seconds:
                # flush current chunk as a segment
                result.append({
                    "start": round(chunk[0]["start"], 2),
                    "end": round(chunk[-1]["end"], 2),
                    "text": _join_words(chunk),
                })
                chunk = []
            chunk.append(words[i + 1])

        # Final chunk
        if chunk:
            result.append({
                "start": round(chunk[0]["start"], 2),
                "end": round(chunk[-1]["end"], 2),
                "text": _join_words(chunk),
            })

    return result


# Common English abbreviations that end with a dot but are NOT sentence ends.
_SENTENCE_ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "ave", "blvd",
    "dept", "univ", "inc", "ltd", "co", "corp", "etc", "vs", "approx",
    "esp", "edu", "gov", "org", "com",
}


def _is_sentence_end(word: str) -> bool:
    """Return True if *word* ends a sentence (terminal punctuation, not abbrev)."""
    if not word:
        return False
    last = word[-1]
    if last not in (".", "!", "?"):
        return False
    if last == ".":
        stem = word.rstrip(".").lower()
        if stem in _SENTENCE_ABBREV:
            return False
    return True


def _merge_to_full_sentences(segments):
    """Merge short ASR fragments into complete sentences ending with . ! ?

    Collects all word-level timestamps from *segments*, then re-groups
    words into sentences that end at strong terminators (period,
    question-mark, exclamation-mark).  Common abbreviations (Mr., Dr.,
    etc.) are NOT treated as sentence boundaries.

    Returns a fresh segment list with clean sentence boundaries.
    Timestamps are derived from the first and last word of each sentence.
    """
    if not segments:
        return segments

    # Collect every word with its timestamp
    all_words = []
    for seg in segments:
        words = seg.get("words")
        if words:
            all_words.extend(words)

    if len(all_words) < 2:
        return segments  # not enough word data to re-group

    result = []
    chunk = []
    for w in all_words:
        word_text = w["word"].strip()
        chunk.append(w)
        if _is_sentence_end(word_text):
            result.append({
                "start": round(chunk[0]["start"], 2),
                "end": round(chunk[-1]["end"], 2),
                "text": _join_words(chunk),
            })
            chunk = []

    # Flush any trailing words as the last sentence
    if chunk:
        result.append({
            "start": round(chunk[0]["start"], 2),
            "end": round(chunk[-1]["end"], 2),
            "text": _join_words(chunk),
        })

    return result if result else segments


def _split_segments_on_punctuation(segments):
    """Split segment text on strong terminators (. ! ?) into sentences.

    Used when word alignment is disabled — no word timestamps needed.
    Timestamps are estimated proportionally by character position.
    """
    result = []
    for seg in segments:
        text = seg["text"]
        start_t = seg["start"]
        end_t = seg["end"]
        duration = end_t - start_t
        if duration <= 0:
            result.append(seg)
            continue
        parts = re.split(r"(?<=[.!?。！？])\s*", text)
        if len(parts) <= 1:
            result.append(seg)
            continue
        total_chars = sum(len(p) for p in parts) or 1
        cur = start_t
        for part in parts:
            if not part.strip():
                continue
            ratio = len(part) / total_chars
            part_dur = duration * ratio
            result.append({
                "start": round(cur, 2),
                "end": round(cur + part_dur, 2),
                "text": part.strip(),
            })
            cur += part_dur
    return result


def _run_whisper_asr(conn, video_id, wav_path):
    """Transcribe audio and insert sentences.  Supports two engines:

    - ``"whisperx"`` — WhisperX with optional word alignment
    - ``"whisper"``  — Faster-Whisper (streaming progress)
    """
    def _log(category, message):
        push_sselog(category, message, video_id)

    model, language, engine = _get_whisper_model(conn)
    lang_param = None if language == "auto" else language

    # ── Faster-Whisper path (streaming) ──────────────────────────────
    if engine == "whisper":
        beam_row = conn.execute(
            "SELECT value FROM config WHERE key='asr_beam_size'"
        ).fetchone()
        beam_size = int(beam_row["value"]) if beam_row else 5

        vad_row = conn.execute(
            "SELECT value FROM config WHERE key='asr_vad_filter'"
        ).fetchone()
        vad_filter = vad_row["value"].lower() in ("true", "1", "yes") if vad_row else False

        segments_iter, info = model.transcribe(
            str(wav_path), beam_size=beam_size, language=lang_param,
            vad_filter=vad_filter,
            repetition_penalty=1.2,
            no_repeat_ngram_size=3,
            condition_on_previous_text=False,
        )
        total_duration = info.duration
        last_progress = 25

        conn.execute("BEGIN")
        try:
            idx = 0
            for segment in segments_iter:
                idx += 1
                if idx % 10 == 0:
                    with _state_lock:
                        if video_id in _cancel_set:
                            conn.execute("ROLLBACK")
                            return
                conn.execute(
                    """INSERT INTO asr_sentences
                       (video_id, paragraph_id, sentence_index,
                        start_time, end_time, text)
                       VALUES (?, NULL, ?, ?, ?, ?)""",
                    (video_id, idx, round(segment.start, 2),
                     round(segment.end, 2), segment.text),
                )
                if total_duration > 0:
                    pct = segment.end / total_duration
                    overall = 25 + int(pct * 44)
                    if overall > last_progress and overall < 70:
                        _log("[PROGRESS]", str(overall))
                        last_progress = overall
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return

    # ── WhisperX path ───────────────────────────────────────────────
    batch_size_row = conn.execute(
        "SELECT value FROM config WHERE key='asr_batch_size'"
    ).fetchone()
    batch_size = int(batch_size_row["value"]) if batch_size_row else 32

    _log("[ASR]", "模型就绪，正在转录…")
    _log("[PROGRESS]", "30")

    result = model.transcribe(
        str(wav_path), batch_size=batch_size, language=lang_param
    )
    segments = result["segments"]

    # Optional word alignment
    align_row = conn.execute(
        "SELECT value FROM config WHERE key='asr_word_align'"
    ).fetchone()
    do_align = align_row["value"].lower() in ("true", "1", "yes") if align_row else False

    if do_align:
        detected_lang = result.get("language", lang_param or "en")
        _log("[ASR]", f"加载对齐模型 (语言: {detected_lang})…")
        _log("[PROGRESS]", "32")
        try:
            model_a, metadata = whisperx.load_align_model(
                language_code=detected_lang,
                device=getattr(model, "device", "cuda"),
            )
            _log("[ASR]", "正在对齐词级时间戳…")
            _log("[PROGRESS]", "35")
            aligned = whisperx.align(
                segments, model_a, metadata, str(wav_path),
                device=getattr(model, "device", "cuda"),
            )
            segments = aligned["segments"]
            _log("[ASR]", "对齐完成")
            _log("[PROGRESS]", "40")
            del model_a, metadata, aligned
            import torch as _torch
            if _torch.cuda.is_available():
                _torch.cuda.empty_cache()
        except Exception as exc:
            _log("[ASR]", f"词对齐失败，回退标点切分: {exc}")
            segments = _split_segments_on_punctuation(segments)

        gap_row = conn.execute(
            "SELECT value FROM config WHERE key='asr_vad_silence'"
        ).fetchone()
        gap_threshold = float(gap_row["value"]) if gap_row else 0.5
        _log("[ASR]", f"gap_threshold={gap_threshold}s  raw={len(segments)}")
        segments = _split_on_word_gaps(segments, gap_threshold)
        _log("[ASR]", f"after word-gap split → {len(segments)}")
        segments = _merge_to_full_sentences(segments)
        _log("[ASR]", f"after full-sentence merge → {len(segments)}")
    else:
        # Fast path: no alignment, just split raw segments on punctuation
        _log("[ASR]", f"词对齐已禁用，标点切分 raw={len(segments)}")
        segments = _split_segments_on_punctuation(segments)
        # Fallback: split oversized segments without any sentence terminators
        oversized = sum(1 for s in segments if len(s["text"]) > 150 and not re.search(r"[.!?。！？]", s["text"]))
        if oversized:
            new_segs = []
            for s in segments:
                if len(s["text"]) > 150 and not re.search(r"[.!?。！？]", s["text"]):
                    txt = s["text"]
                    dur = s["end"] - s["start"]
                    chunk_size = max(80, len(txt) // max(1, len(txt) // 100))
                    cur = 0
                    cur_t = s["start"]
                    while cur < len(txt):
                        end = min(cur + chunk_size, len(txt))
                        if end < len(txt):
                            # Prefer space (EN), then CJK comma, then any boundary
                            space = txt.rfind(" ", cur, end)
                            if space > cur:
                                end = space + 1
                            else:
                                comma = max(txt.rfind("、", cur, end), txt.rfind("，", cur, end))
                                if comma > cur:
                                    end = comma + 1
                        new_segs.append({
                            "start": round(cur_t, 2),
                            "end": round(cur_t + dur * (end - cur) / len(txt), 2),
                            "text": txt[cur:end].strip(),
                        })
                        cur_t += dur * (end - cur) / len(txt)
                        cur = end
                    continue
                new_segs.append(s)
            segments = new_segs
            _log("[ASR]", f"fallback chunk split → {len(segments)} segments")
        else:
            _log("[ASR]", f"after punctuation split → {len(segments)} segments")

    total_duration = segments[-1]["end"] if segments else 0.0
    last_progress = 30

    conn.execute("BEGIN")
    try:
        for idx, segment in enumerate(segments, start=1):
            if idx % 10 == 0:
                with _state_lock:
                    if video_id in _cancel_set:
                        conn.execute("ROLLBACK")
                        return
            conn.execute(
                """INSERT INTO asr_sentences
                   (video_id, paragraph_id, sentence_index,
                    start_time, end_time, text)
                   VALUES (?, NULL, ?, ?, ?, ?)""",
                (video_id, idx, round(segment["start"], 2),
                 round(segment["end"], 2), segment["text"]),
            )
            if total_duration > 0:
                pct = segment["end"] / total_duration
                overall = 30 + int(pct * 39)
                if overall > last_progress and overall < 70:
                    _log("[PROGRESS]", str(overall))
                    last_progress = overall
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _breakpoints_to_groups(breakpoints, total_sentences: int) -> list[dict]:
    """Convert LLM-returned break points into paragraph groups.

    A break-point list [1, 5, 8, 15] with 20 total sentences produces:
    paragraph 1: sentences [1,2,3,4], paragraph 2: [5,6,7], etc.

    This guarantees 100% sentence coverage by construction — no
    sentence can be lost, eliminating the auto-repair path entirely.
    """
    if not isinstance(breakpoints, list):
        raise RuntimeError(
            f"LLM 返回格式错误：期望 JSON 数组，实际收到 {type(breakpoints).__name__}"
        )

    # --- Clean: deduplicate, keep only valid integers in range -------------
    seen: set[int] = set()
    cleaned: list[int] = []
    for bp in breakpoints:
        if not isinstance(bp, int):
            continue  # skip non-integer
        if bp < 1 or bp > total_sentences:
            continue  # skip out-of-range
        if bp in seen:
            continue
        seen.add(bp)
        cleaned.append(bp)

    if not cleaned:
        cleaned = [1]  # fallback: single paragraph covering all sentences

    cleaned.sort()

    # Always start at sentence 1
    if cleaned[0] != 1:
        cleaned.insert(0, 1)

    # --- Derive paragraph groups from break points -------------------------
    groups: list[dict] = []
    for i, start in enumerate(cleaned):
        end = cleaned[i + 1] if i + 1 < len(cleaned) else total_sentences + 1
        indices = list(range(start, end))
        groups.append({
            "paragraph_index": i + 1,
            "sentence_indices": indices,
        })

    return groups


def _persist_paragraphs(conn, video_id, sentences, groups):
    """Insert paragraph groups into corpus_paragraphs and backfill asr_sentences."""
    conn.execute("BEGIN")
    try:
        for group in groups:
            para_idx = group["paragraph_index"]
            indices = group["sentence_indices"]
            group_sentences = [
                s for s in sentences
                if s["sentence_index"] in indices
            ]
            if not group_sentences:
                continue
            group_sentences.sort(key=lambda s: indices.index(s["sentence_index"]))
            text = "".join(s["text"] for s in group_sentences)
            start_time = round(group_sentences[0]["start_time"], 2)
            end_time = round(group_sentences[-1]["end_time"], 2)
            cursor = conn.execute(
                """INSERT INTO corpus_paragraphs
                   (video_id, paragraph_index, start_time, end_time, text)
                   VALUES (?, ?, ?, ?, ?)""",
                (video_id, para_idx, start_time, end_time, text),
            )
            paragraph_id = cursor.lastrowid
            for si in indices:
                conn.execute(
                    """UPDATE asr_sentences
                       SET paragraph_id=?
                       WHERE video_id=? AND sentence_index=?""",
                    (paragraph_id, video_id, si),
                )
        conn.execute(
            "UPDATE videos SET status='done', error_message=NULL WHERE id=?",
            (video_id,),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _embedding_merge(sentences, model_name="paraphrase-multilingual-MiniLM-L12-v2", percentile=30) -> list[dict]:
    """Group sentences into paragraphs using embedding similarity.

    Computes cosine similarity between consecutive sentences.  The
    bottom *percentile*% are treated as semantic jumps → paragraph
    boundary.  Falls back to time-gap-only (>3 s) when the embedding
    model is unavailable.
    """
    total = len(sentences)
    if total < 2:
        return [{"paragraph_index": 1, "sentence_indices": [s["sentence_index"] for s in sentences]}], []

    model = _get_embedding_model(model_name)
    if model is None:
        # Fallback: split on gaps > 3 seconds
        groups = []
        chunk = [sentences[0]["sentence_index"]]
        for i in range(total - 1):
            gap = sentences[i + 1]["start_time"] - sentences[i]["end_time"]
            if gap > 3.0:
                groups.append(chunk)
                chunk = []
            chunk.append(sentences[i + 1]["sentence_index"])
        if chunk:
            groups.append(chunk)
        return [
            {"paragraph_index": i + 1, "sentence_indices": g}
            for i, g in enumerate(groups)
        ], []

    texts = [s["text"] for s in sentences]
    embs = model.encode(texts, show_progress_bar=False)
    sims = [float(embs[i] @ embs[i + 1]) for i in range(total - 1)]

    # Dynamic threshold: mean - N * std_dev
    # Higher sensitivity → lower threshold → more splits
    mean_sim = sum(sims) / len(sims)
    variance = sum((s - mean_sim) ** 2 for s in sims) / len(sims)
    std_sim = variance ** 0.5
    # Higher slider → more splits.  5 → mean-0.95σ (few), 95 → mean-0.05σ (many)
    sensitivity = (100 - percentile) / 100.0
    threshold = mean_sim - sensitivity * std_sim

    # Build groups: split where similarity < threshold
    groups = []
    chunk = [sentences[0]["sentence_index"]]
    for i in range(total - 1):
        if sims[i] < threshold:
            groups.append(chunk)
            chunk = []
        chunk.append(sentences[i + 1]["sentence_index"])
    if chunk:
        groups.append(chunk)

    return [
        {"paragraph_index": i + 1, "sentence_indices": g}
        for i, g in enumerate(groups)
    ], sims


def _valley_merge(sentences, model_name, depth=0.15):
    """Group sentences by detecting valley points in the similarity curve.

    A valley is a local minimum where the similarity dips significantly
    below its neighbours — regardless of absolute value.  *depth*
    controls how deep a dip must be (0.05=shallow, 0.3=sharp).
    """
    total = len(sentences)
    if total < 3:
        return _embedding_merge(sentences, model_name, percentile=30)

    model = _get_embedding_model(model_name)
    if model is None:
        return _embedding_merge(sentences, model_name, percentile=30)

    texts = [s["text"] for s in sentences]
    embs = model.encode(texts, show_progress_bar=False)
    sims = [float(embs[i] @ embs[i + 1]) for i in range(total - 1)]

    # Detect valleys: lowest point in 3-window with significant dip
    valleys = set()
    for i in range(1, len(sims) - 1):
        left, mid, right = sims[i - 1], sims[i], sims[i + 1]
        if mid < left and mid < right:
            peak = max(left, right)
            if peak > 0 and (peak - mid) / peak >= depth:
                valleys.add(i)

    # Build groups: split at each valley
    groups, chunk = [], [sentences[0]["sentence_index"]]
    for i in range(total - 1):
        if i in valleys:
            groups.append(chunk)
            chunk = []
        chunk.append(sentences[i + 1]["sentence_index"])
    if chunk:
        groups.append(chunk)

    return [
        {"paragraph_index": i + 1, "sentence_indices": g}
        for i, g in enumerate(groups)
    ], sims


def _run_llm_paragraph_merge(conn, video_id: int) -> None:
    """Call Ollama API to semantically merge ASR sentences into paragraphs.

    Auto-chunks the input when the sentence payload exceeds the model's
    context window (32K tokens for qwen2.5).  Each chunk is sent
    independently and the results are merged.
    """
    def _log(category, message):
        push_sselog(category, message, video_id)

    # --- Cancel check ----------------------------------------------------------
    with _state_lock:
        if video_id in _cancel_set:
            return

    # --- Read config ---------------------------------------------------------
    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_endpoint'"
    ).fetchone()
    endpoint = row["value"] if row else "http://localhost:11434"

    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_model'"
    ).fetchone()
    model_name = row["value"] if row else "qwen2.5:14b-instruct"

    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_temperature'"
    ).fetchone()
    temperature = float(row["value"]) if row else 0.0

    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_prompt'"
    ).fetchone()
    prompt_template = (
        row["value"] if row
        else "You are a classroom discourse analyst. Below is an ASR transcript..."
    )

    # --- Read all sentences -----------------------------------------------
    sentences = conn.execute(
        """SELECT sentence_index, start_time, end_time, text
           FROM asr_sentences
           WHERE video_id=?
           ORDER BY sentence_index""",
        (video_id,),
    ).fetchall()

    if not sentences:
        raise RuntimeError(
            f"视频 {video_id} 没有 asr_sentences 数据，无法进行段落合并"
        )

    total = len(sentences)

    sentences_payload = [
        {
            "sentence_index": s["sentence_index"],
            "start_time": s["start_time"],
            "end_time": s["end_time"],
            "text": s["text"],
        }
        for s in sentences
    ]

    # --- Merge mode ---------------------------------------------------------
    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_merge_mode'"
    ).fetchone()
    merge_mode = row["value"] if row else "llm"

    # Embedding-only mode: skip LLM entirely
    if merge_mode == "embedding":
        _log("[LLM]", "合并模式: embedding")
        emb_model = conn.execute(
            "SELECT value FROM config WHERE key='llm_embedding_model'"
        ).fetchone()
        emb_model_name = emb_model["value"] if emb_model else "paraphrase-multilingual-MiniLM-L12-v2"
        emb_thresh = conn.execute(
            "SELECT value FROM config WHERE key='llm_embedding_threshold'"
        ).fetchone()
        emb_percentile = int(float(emb_thresh["value"])) if emb_thresh else 30
        emb_strat_row = conn.execute(
            "SELECT value FROM config WHERE key='llm_embedding_strategy'"
        ).fetchone()
        emb_strategy = emb_strat_row["value"] if emb_strat_row else "stddev"

        if emb_strategy == "valley":
            # Higher slider → lower depth threshold → more valleys detected
            depth = (100 - emb_percentile) / 500.0  # 5→0.19, 50→0.10, 95→0.01
            groups, sims = _valley_merge(sentences_payload, emb_model_name, depth)
            _log("[LLM]", f"valley merge (depth={depth:.2f}) → {len(groups)} paragraphs")
        else:
            groups, sims = _embedding_merge(sentences_payload, emb_model_name, emb_percentile)
        # Store gap similarities for frontend display.  `sims` is empty when
        # the embedding model is unavailable (time-gap fallback) or when there
        # are fewer than 2 sentences — iterate over it directly so those cases
        # skip the UPDATE loop instead of raising IndexError.
        conn.execute("BEGIN")
        for i, sim in enumerate(sims):
            conn.execute(
                "UPDATE asr_sentences SET gap_similarity=? WHERE video_id=? AND sentence_index=?",
                (round(sim, 4), video_id, i + 1),
            )
        conn.execute("COMMIT")
        _log("[LLM]", f"embedding merge → {len(groups)} paragraphs")
        _log("[PROGRESS]", "85")
        _persist_paragraphs(conn, video_id, sentences, groups)
        _log("[DONE]", f"paragraph merge done: {len(groups)} paragraphs")
        _log("[PROGRESS]", "100")
        return

    _log("[LLM]", f"合并模式: {merge_mode}")
    payload_json = json.dumps(sentences_payload, ensure_ascii=False)

    # --- Chunking: split if payload exceeds ~10K tokens (30K chars) ---------
    # Conservative: qwen2.5 has 32K context; we target 10K input per chunk
    # to leave plenty of headroom for the model to think + output.
    MAX_PAYLOAD_CHARS = 30000
    system_msg = "Output ONLY a JSON array, nothing else."

    def _call_llm_chunk(payload_str, label):
        # Retry loop: up to 3 attempts per chunk
        last_error = None
        for attempt in range(1, 4):
            full_prompt = prompt_template + "\n\n" + payload_str
            tag = f"{label}" if attempt == 1 else f"{label} (重试 {attempt-1})"
            _log("[LLM]", f"{tag} 调用 {model_name}...")

            content_parts = []
            token_count = 0
            last_push = 0
            # Slightly increase temperature on retry to vary output
            t = temperature + (attempt - 1) * 0.1

            try:
                with httpx.Client(timeout=300.0) as client:
                    with client.stream(
                        "POST",
                        f"{endpoint.rstrip('/')}/api/chat",
                        json={
                            "model": model_name,
                            "messages": [
                                {"role": "system", "content": system_msg},
                                {"role": "user", "content": full_prompt},
                            ],
                            "temperature": t,
                            "stream": True,
                            "options": {
                                "num_predict": -1,  # unlimited
                            },
                        },
                    ) as resp:
                        if resp.status_code != 200:
                            raise RuntimeError(
                                f"Ollama API 返回状态 {resp.status_code}: "
                                f"{resp.text[:200]}"
                            )
                        for line in resp.iter_lines():
                            if not line.strip():
                                continue
                            # Cancel check every 16 tokens
                            if token_count % 16 == 0 and token_count > 0:
                                with _state_lock:
                                    if video_id in _cancel_set:
                                        _log("[INFO]", f"{tag} 已取消")
                                        return None  # signal cancellation
                            try:
                                chunk = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            msg = chunk.get("message", {})
                            piece = msg.get("content", "")
                            if piece:
                                content_parts.append(piece)
                            token_count += 1
                            if token_count - last_push >= 8:
                                _log(
                                    "[LLM]",
                                    f"{tag} generating... {token_count} tokens",
                                )
                                last_push = token_count

            except httpx.HTTPError as exc:
                last_error = RuntimeError(f"Ollama API call failed: {exc}")
                _log("[LLM]", f"{tag} HTTP error, will retry...")
                continue

            content = "".join(content_parts)
            _log("[LLM]", f"{tag} total {token_count} tokens")

            # Parse JSON
            groups = None
            try:
                groups = json.loads(content)
            except json.JSONDecodeError:
                pass

            if groups is None:
                m = re.search(r"```(?:json)?\s*(\[.*\])\s*```", content, re.DOTALL)
                if m:
                    try:
                        groups = json.loads(m.group(1))
                    except json.JSONDecodeError:
                        pass

            if groups is None:
                start = content.find("[")
                if start >= 0:
                    depth = 0
                    for i in range(start, len(content)):
                        ch = content[i]
                        if ch == "[":
                            depth += 1
                        elif ch == "]":
                            depth -= 1
                            if depth == 0:
                                try:
                                    groups = json.loads(content[start:i + 1])
                                except json.JSONDecodeError:
                                    pass
                                break

            if groups is not None:
                return groups

            # If we get here, parsing failed — retry
            last_error = RuntimeError(
                f"{tag} LLM returned non-JSON "
                f"(starts: {content[:200]!r}, ends: {content[-200:]!r})"
            )
            if attempt < 3:
                _log("[LLM]", f"{tag} 解析失败，重试…")

        raise last_error  # type: ignore[misc]

    # Single chunk if it fits; otherwise split at sentence boundaries
    if len(payload_json) <= MAX_PAYLOAD_CHARS:
        breakpoints = _call_llm_chunk(payload_json, "")
        if breakpoints is None:
            return  # cancelled
        _log("[PROGRESS]", "80")
    else:
        # Split into chunks that each fit within MAX_PAYLOAD_CHARS.
        # Track the sentence range for each chunk so we can map the LLM's
        # chunk-relative break points back to global sentence_index values.
        chunks: list[tuple[str, int, int]] = []  # (json_str, first_global_idx, count)
        current = "["
        chunk_start = 0  # index into sentences_payload
        chunk_count = 0
        for idx, sp in enumerate(sentences_payload):
            entry = json.dumps(sp, ensure_ascii=False)
            if len(current) + len(entry) + 2 > MAX_PAYLOAD_CHARS and current != "[":
                chunks.append((current + "\n]", chunk_start, chunk_count))
                current = "[" + entry
                chunk_start = idx
                chunk_count = 1
            else:
                if current == "[":
                    current += entry
                else:
                    current += "," + entry
                chunk_count += 1
        if current != "[":
            chunks.append((current + "\n]", chunk_start, chunk_count))

        _log("[LLM]", f"input too long ({total} sentences), split into {len(chunks)} chunks...")
        all_breakpoints: list[int] = []
        for i, (chunk_str, chunk_start_idx, chunk_cnt) in enumerate(chunks):
            chunk_bp = _call_llm_chunk(chunk_str, f"Chunk {i+1}/{len(chunks)}")
            if chunk_bp is None:
                return  # cancelled — caller handles cleanup
            # Map chunk-relative break points to global sentence_index values
            chunk_sentences = sentences_payload[chunk_start_idx:chunk_start_idx + chunk_cnt]
            for bp in chunk_bp:
                if isinstance(bp, int) and 1 <= bp <= chunk_cnt:
                    all_breakpoints.append(chunk_sentences[bp - 1]["sentence_index"])
            pct = 75 + (i + 1) * 5 // len(chunks)
            _log("[PROGRESS]", str(pct))
        breakpoints = all_breakpoints

    # --- Cancel check -------------------------------------------------------
    with _state_lock:
        if video_id in _cancel_set:
            return

    # --- Convert break points → paragraph groups (guarantees 100% coverage) -
    groups = _breakpoints_to_groups(breakpoints, total)

    # --- Semantic break-point refinement (optional) -------------------------
    # For each paragraph, check if there are natural sub-breaks using
    # embedding similarity + time gap.  LLM does the coarse grouping;
    # Semantic refinement: "hybrid" mode always runs it; "llm" never; "embedding" already returned.
    do_refine = (merge_mode == "hybrid")

    # Hybrid mode: read the user's chosen embedding model for refinement
    if do_refine:
        emb_model_row = conn.execute(
            "SELECT value FROM config WHERE key='llm_embedding_model'"
        ).fetchone()
        emb_model_name = emb_model_row["value"] if emb_model_row else "paraphrase-multilingual-MiniLM-L12-v2"

    if do_refine:
        sent_by_index = {s["sentence_index"]: s for s in sentences}
        refined_groups: list[dict] = []
        split_count = 0
        for g in groups:
            indices = g["sentence_indices"]
            para_sentences = [
                {
                    "text": sent_by_index[si]["text"],
                    "start_time": sent_by_index[si]["start_time"],
                    "end_time": sent_by_index[si]["end_time"],
                    "sentence_index": si,
                }
                for si in indices
            ]
            breaks = _find_break_points(para_sentences, emb_model_name)
            if not breaks:
                refined_groups.append(g)
            else:
                # Split at break points
                start = 0
                for bp in breaks:
                    refined_groups.append({
                        "paragraph_index": 0,
                        "sentence_indices": indices[start:bp],
                    })
                    start = bp
                    split_count += 1
                # Remainder after last break
                refined_groups.append({
                    "paragraph_index": 0,
                    "sentence_indices": indices[start:],
                })

        if split_count:
            groups = refined_groups
            # Renumber
            for i, g in enumerate(groups):
                g["paragraph_index"] = i + 1
            _log("[LLM]", f"语义精修：找到 {split_count} 个自然断点")

        # Store inter-sentence similarities for frontend display
        model = _get_embedding_model(emb_model_name)
        if model is not None:
            texts = [s["text"] for s in sentences_payload]
            embs = model.encode(texts, show_progress_bar=False)
            conn.execute("BEGIN")
            for i in range(total - 1):
                sim = round(float(embs[i] @ embs[i + 1]), 4)
                conn.execute(
                    "UPDATE asr_sentences SET gap_similarity=? WHERE video_id=? AND sentence_index=?",
                    (sim, video_id, i + 1),
                )
            conn.execute("COMMIT")
    else:
        _log("[LLM]", "语义精修已禁用，跳过")

    _log("[LLM]", f"parsed {len(groups)} paragraphs")
    _log("[PROGRESS]", "85")

    # --- Transaction: persist paragraphs ----------------------------------
    _persist_paragraphs(conn, video_id, sentences, groups)

    _log("[DONE]", f"paragraph merge done: {len(groups)} paragraphs")
    _log("[PROGRESS]", "100")


def _unload_ollama_model(conn) -> None:
    """Ask Ollama to unload the LLM and free its GPU memory.

    Sends a tiny /api/chat request with ``keep_alive: 0`` so Ollama
    drops the model immediately after responding.  Failures are
    silent — Ollama may not be running or may already have unloaded.
    """
    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_endpoint'"
    ).fetchone()
    endpoint = row["value"] if row else "http://localhost:11434"

    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_model'"
    ).fetchone()
    model_name = row["value"] if row else "qwen2.5:14b-instruct"

    push_sselog("[LLM]", "正在释放 Ollama 显存…")
    try:
        with httpx.Client(timeout=10.0) as client:
            client.post(
                f"{endpoint.rstrip('/')}/api/chat",
                json={
                    "model": model_name,
                    "messages": [{"role": "user", "content": "."}],
                    "keep_alive": 0,
                    "stream": False,
                },
            )
        push_sselog("[INFO]", "Ollama 显存已释放")
    except Exception:
        pass  # Ollama may already be unloaded or unreachable


def _process_video_task(video_id: int) -> None:
    """Run the processing pipeline for one video: FFmpeg + Whisper ASR + LLM merge.

    Status transitions: pending/failed -> processing -> done (success) or
    failed (exception / non-zero return code).  On success the .wav file is
    removed; on failure it is preserved for troubleshooting.

    Log events are pushed to the SSE stream at every key stage so the
    frontend console can show real-time progress.
    """
    global _whisper_model, _whisper_model_config, _whisper_engine

    def _log(category, message):
        push_sselog(category, message, video_id)

    conn = get_db(str(DB_PATH))
    wav_path = None
    try:
        # --- Transition to processing ----------------------------------------
        _log("[INFO]", "开始提取视频音频轨… ffmpeg -i input.mp4 -ac 1 -ar 16000")
        _log("[PROGRESS]", "5")

        conn.execute(
            "UPDATE videos SET status='processing' WHERE id=?", (video_id,)
        )
        conn.commit()

        # --- Resolve the source video path -----------------------------------
        row = conn.execute(
            "SELECT path FROM videos WHERE id=?", (video_id,)
        ).fetchone()
        if not row:
            return
        video_path = PROJECT_ROOT / row["path"]

        # --- Re-merge shortcut: skip ASR if sentences already exist ----------
        existing = conn.execute(
            "SELECT COUNT(*) FROM asr_sentences WHERE video_id=?",
            (video_id,),
        ).fetchone()
        if existing and existing[0] > 0:
            _log("[INFO]", f"检测到 {existing[0]} 条已有 ASR 句子，跳过转录直接合并")
            _log("[PROGRESS]", "70")
            _run_llm_paragraph_merge(conn, video_id)
            _unload_ollama_model(conn)
            return

        # --- Prepare output directory ----------------------------------------
        tmp_dir = PROJECT_ROOT / os.environ.get("CORPUS_TMP_PATH", "tmp")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        wav_path = tmp_dir / f"{video_id}.wav"

        # --- Invoke FFmpeg ---------------------------------------------------
        result = subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", str(video_path),
                "-vn",            # discard video stream
                "-ac", "1",       # mono
                "-ar", "16000",   # 16 kHz sample rate
                "-f", "wav",
                str(wav_path),
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode != 0:
            raise RuntimeError(
                f"FFmpeg failed (rc={result.returncode}): {result.stderr.strip()}"
            )

        # --- Cancel check: if stop was requested during FFmpeg, abort early ---
        with _state_lock:
            if video_id in _cancel_set:
                _cancel_set.discard(video_id)
                # The stop endpoint already cleared asr_sentences and reset
                # status to 'pending'.  Just clean up and return.
                if wav_path.exists():
                    wav_path.unlink()
                return

        # FFmpeg completed – this accounts for 20 % of total progress.
        wav_size_mb = wav_path.stat().st_size / (1024 * 1024) if wav_path.exists() else 0.0
        _log("[INFO]", f"音频提取完成，文件大小 {wav_size_mb:.1f}MB")
        _log("[PROGRESS]", "20")

        # ---- ASR phase --------------------------------------------------------
        _log("[ASR]", "加载 ASR 模型…")
        _log("[PROGRESS]", "25")
        _run_whisper_asr(conn, video_id, wav_path)
        _log("[PROGRESS]", "70")
        _log("[DONE]", "ASR 转写完成 → asr_sentences")

        # Free GPU memory after ASR
        _whisper_model = None
        _whisper_model_config = None
        _whisper_engine = None
        import torch as _torch
        if _torch.cuda.is_available():
            _torch.cuda.empty_cache()
            _log("[INFO]", "WhisperX 显存已释放")

        # Cancel check: stop was requested during Whisper
        with _state_lock:
            if video_id in _cancel_set:
                _cancel_set.discard(video_id)
                if wav_path.exists():
                    wav_path.unlink()
                return

        # ---- LLM phase: semantic paragraph merge ------------------------------
        _run_llm_paragraph_merge(conn, video_id)

        # --- Cancel check + cleanup -------------------------------------------
        with _state_lock:
            if video_id in _cancel_set:
                _cancel_set.discard(video_id)
                # stop endpoint already cleared asr_sentences + paragraphs
                # and reset status.
                if wav_path.exists():
                    wav_path.unlink()
                return

            # --- Success: clean up wav ----------------------------------------
            if wav_path.exists():
                wav_path.unlink()
            # Status already set to 'done' by _run_llm_paragraph_merge

        # Unload Ollama model to free GPU memory after everything else.
        _unload_ollama_model(conn)

    except Exception as exc:
        # Push full traceback to SSE console
        _log("[ERROR]", tb_module.format_exc())

        error_msg = tb_module.format_exc()
        # Truncate overly long messages so the DB column stays manageable.
        if len(error_msg) > 1000:
            error_msg = error_msg[:1000]
        conn.execute(
            "UPDATE videos SET status='failed', error_message=? WHERE id=?",
            (error_msg, video_id),
        )
        conn.commit()
    finally:
        # The cancel flag must never outlive its task: if an exception (or an
        # early return) skipped the in-pipeline checkpoints, a leftover flag
        # would silently abort the NEXT run of this video at the first
        # checkpoint.  Discard is idempotent, so this is safe on every path.
        with _state_lock:
            _cancel_set.discard(video_id)
        conn.close()


def _worker_loop() -> None:
    """Block on the queue forever, processing each video_id in order."""
    while True:
        video_id = _task_queue.get()
        if video_id is None:          # sentinel value – shut down
            break
        try:
            _process_video_task(video_id)
        except Exception:
            # A single failing task must never bring down the worker thread;
            # the per-task handler already persisted the error to the DB.
            pass


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Startup: initialise SQLite database, SSE log infrastructure,
    and ensure the worker is running."""
    global _event_loop
    _event_loop = asyncio.get_running_loop()
    init_db(str(DB_PATH))
    _ensure_worker()


    yield
    # Shutdown: send sentinel to all subscriber queues so SSE generators exit
    with _subscriber_lock:
        shutdown_queues = _subscriber_queues.copy()
        _subscriber_queues.clear()
    for q in shutdown_queues:
        q.put_nowait(None)


app = FastAPI(lifespan=lifespan)


VALID_CONFIG_KEYS = {
    "asr_model_size",
    "asr_device",
    "asr_language",
    "asr_batch_size",
    "asr_vad_silence",
    "asr_engine",
    "asr_word_align",
    "asr_beam_size",
    "asr_vad_filter",
    "asr_num_workers",
    "llm_endpoint",
    "llm_model",
    "llm_temperature",
    "llm_prompt",
    "llm_merge_mode",
    "llm_embedding_model",
    "llm_embedding_threshold",
    "llm_embedding_strategy",
    "video_storage_path",
}


@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the single-page application shell."""
    return HTMLResponse(content=HTML_PATH.read_text(encoding="utf-8"))


@app.get("/db-viewer.html", response_class=HTMLResponse)
async def serve_db_viewer():
    """Serve the standalone DB viewer page."""
    return HTMLResponse(content=DBVIEWER_PATH.read_text(encoding="utf-8"))


@app.get("/corpus.db")
async def serve_corpus_db():
    """Serve the SQLite database file for the DB viewer."""
    return FileResponse(
        str(DB_PATH),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/corpus/videos")
async def get_videos():
    """Return all videos ordered by upload time (newest first).

    Each video object includes id, name, path, duration, file_size, status,
    error_message, uploaded_at, and para_count (number of corpus_paragraphs).
    """
    conn = get_db(str(DB_PATH))
    rows = conn.execute(
        """SELECT v.id, v.name, v.path, v.duration, v.file_size,
                  v.status, v.error_message, v.uploaded_at,
                  v.course_id,
                  c.name       AS course_name,
                  c.teacher_id AS teacher_id,
                  t.name       AS teacher_name,
                  (SELECT COUNT(*) FROM corpus_paragraphs
                   WHERE video_id = v.id) AS para_count,
                  (SELECT COUNT(*) FROM asr_sentences
                   WHERE video_id = v.id) AS asr_count
           FROM videos v
           LEFT JOIN courses  c ON c.id = v.course_id
           LEFT JOIN teachers t ON t.id = c.teacher_id
           ORDER BY v.uploaded_at DESC"""
    ).fetchall()
    conn.close()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "path": row["path"],
            "duration": row["duration"],
            "file_size": row["file_size"],
            "status": row["status"],
            "error_message": row["error_message"],
            "uploaded_at": row["uploaded_at"],
            "para_count": row["para_count"],
            "asr_count": row["asr_count"],
            # 归属：course_id 为 NULL 表示未分类，此时三个名字字段一并为 None
            "course_id": row["course_id"],
            "course_name": row["course_name"],
            "teacher_id": row["teacher_id"],
            "teacher_name": row["teacher_name"],
        }
        for row in rows
    ]


@app.get("/api/corpus/config")
async def get_config():
    """Return all config rows as a JSON object {key: value}."""
    conn = get_db(str(DB_PATH))
    rows = conn.execute("SELECT key, value FROM config").fetchall()
    conn.close()
    return {row["key"]: row["value"] for row in rows}


@app.put("/api/corpus/config")
async def put_config(payload: dict[str, str]):
    """Batch UPSERT config keys.  Returns 400 if any key is invalid."""
    unknown = set(payload.keys()) - VALID_CONFIG_KEYS
    if unknown:
        return JSONResponse(
            status_code=400,
            content={"detail": f"Unknown config keys: {', '.join(sorted(unknown))}"},
        )

    conn = get_db(str(DB_PATH))
    conn.executemany(
        "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
        list(payload.items()),
    )
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.post("/api/corpus/upload")
async def upload_video(
    file: UploadFile = File(...),
    course_id: str | None = Form(default=None),
):
    """Receive an .mp4 video, save to disk, and register in the database.

    Returns 202 Accepted with {video_id} on success.
    Does NOT automatically push to the processing queue.
    """
    # --- Validate file extension --------------------------------------------
    if not file.filename or not file.filename.lower().endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Only .mp4 files are accepted")

    # --- Resolve storage path from config -----------------------------------
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT value FROM config WHERE key = 'video_storage_path'"
    ).fetchone()
    config_path = row["value"] if row else "../00-data/uploadvideo"
    # Allow env-var override (keeps test runs from touching production data).
    storage_dir = PROJECT_ROOT / os.environ.get("CORPUS_VIDEO_PATH", config_path)
    storage_dir.mkdir(parents=True, exist_ok=True)

    # --- Generate a collision-free filename ---------------------------------
    base_name = Path(file.filename).stem
    safe_name = f"{base_name}.mp4"
    dest_path = storage_dir / safe_name
    if dest_path.exists():
        # Append a timestamp prefix so two uploads with the same name never
        # overwrite each other.
        ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        safe_name = f"{base_name}_{ts}.mp4"
        dest_path = storage_dir / safe_name

    # --- Write uploaded content to disk -------------------------------------
    content = await file.read()
    dest_path.write_bytes(content)

    # --- Extract metadata via ffprobe ---------------------------------------
    duration = None
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "json",
                str(dest_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        probe_data = json.loads(result.stdout)
        duration = float(probe_data["format"]["duration"])
    except Exception:
        pass  # duration stays None if ffprobe fails

    file_size = dest_path.stat().st_size

    # --- Resolve optional course attribution --------------------------------
    # The form field arrives as a string; blank / "null" both mean unassigned.
    # An unknown course_id is downgraded to unassigned rather than failing the
    # upload — the file is already on disk and losing it would be worse.
    resolved_course_id: int | None = None
    if course_id not in (None, "", "null"):
        try:
            candidate = int(course_id)
        except (TypeError, ValueError):
            candidate = None
        if candidate is not None and conn.execute(
            "SELECT id FROM courses WHERE id=?", (candidate,)
        ).fetchone() is not None:
            resolved_course_id = candidate

    # --- Insert into videos table -------------------------------------------
    uploaded_at = datetime.now(timezone.utc).isoformat()
    # Path stored relative to PROJECT_ROOT so test assertions work
    rel_path = str(dest_path.relative_to(PROJECT_ROOT)).replace(os.sep, "/")
    cursor = conn.execute(
        """INSERT INTO videos (name, path, duration, file_size, status,
           error_message, uploaded_at, course_id)
           VALUES (?, ?, ?, ?, 'pending', NULL, ?, ?)""",
        (file.filename, rel_path, duration, file_size, uploaded_at,
         resolved_course_id),
    )
    video_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return JSONResponse(status_code=202, content={"video_id": video_id})


@app.post("/api/corpus/process/{video_id}")
async def process_video(video_id: int):
    """Push a video into the background processing queue.

    Returns 202 if the video exists and its status is 'pending' or 'failed'.
    Returns 400 when the status is anything else (already processing / done).
    Returns 404 when the video_id does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, status FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()

    if row is None:
        raise HTTPException(status_code=404, detail="Video not found")

    if row["status"] not in ("pending", "failed"):
        return JSONResponse(
            status_code=400,
            content={
                "detail": (
                    f"Video status is '{row['status']}', "
                    "must be 'pending' or 'failed'"
                )
            },
        )

    _task_queue.put(video_id)
    return JSONResponse(status_code=202, content={"video_id": video_id})


@app.post("/api/corpus/stop/{video_id}")
async def stop_video(video_id: int):
    """Stop the currently-running pipeline for a video.

    Sets a cancel flag so the worker thread aborts early, clears any partial
    asr_sentences data, and resets the video status to 'pending' so it can be
    re-processed later.

    Returns 200 on success.
    Returns 400 when the video is not currently processing.
    Returns 404 when the video_id does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, status FROM videos WHERE id=?", (video_id,)
    ).fetchone()

    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    with _state_lock:
        # Re-read status inside the lock to avoid TOCTOU races with the worker.
        row = conn.execute(
            "SELECT status FROM videos WHERE id=?", (video_id,)
        ).fetchone()
        if row is None or row["status"] != "processing":
            conn.close()
            return JSONResponse(
                status_code=400,
                content={
                    "detail": (
                        f"Video is not currently processing "
                        f"(status='{row['status'] if row else 'unknown'}')"
                    )
                },
            )

        # Set cancel flag so the worker aborts early.
        _cancel_set.add(video_id)

        # Clear partial transcription and paragraph data.
        conn.execute(
            "DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,)
        )
        conn.execute(
            "DELETE FROM asr_sentences WHERE video_id=?", (video_id,)
        )
        # Reset status so the video can be re-processed.
        conn.execute(
            "UPDATE videos SET status='pending', error_message=NULL WHERE id=?",
            (video_id,),
        )
        conn.commit()
        conn.close()

    push_sselog("[INFO]", f"视频 {video_id} 处理已中止，状态重置为 pending", video_id)
    return {"status": "ok", "video_id": video_id}


def _delete_video_children(conn, video_id: int) -> None:
    """Delete all rows from every table that references videos(id).

    Discovers FK relationships dynamically so that any table with a
    ``video_id`` column pointing to ``videos`` is cleaned up — no
    hardcoded table list to maintain.
    """
    # Find every user-table that has a FK referencing videos(id).
    # PRAGMA foreign_key_list returns bare tuples: (id, seq, table, from, to, ...)
    fk_tables: list[str] = []
    for (tname,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name != 'videos'"
    ).fetchall():
        fks = conn.execute(f"PRAGMA foreign_key_list({tname})").fetchall()
        for fk in fks:
            # fk[2] = referenced table, fk[4] = referenced column
            if fk[2] == "videos" and fk[4] == "id":
                fk_tables.append(tname)
                break

    # Delete from every FK-child table.  We loop multiple times in case
    # of inter-table FKs (e.g. asr_sentences → corpus_paragraphs) —
    # earlier deletes unblock later ones.
    remaining = set(fk_tables)
    while remaining:
        for tname in sorted(remaining):
            try:
                conn.execute(f"DELETE FROM {tname} WHERE video_id=?", (video_id,))
                remaining.discard(tname)
            except sqlite3.OperationalError:
                # Table doesn't exist in this DB instance (e.g. test vs prod);
                # skip it — nothing to delete.
                remaining.discard(tname)
            except sqlite3.IntegrityError:
                # Another FK-child still references rows in *this* table;
                # we'll retry after the other table is cleared.
                pass


@app.delete("/api/corpus/video/{video_id}")
async def delete_video(video_id: int):
    """Delete a video, its database rows, and its .mp4 file from disk.

    If the video is currently processing, the pipeline is first stopped
    (cancel flag set, partial data cleared, status reset) before deletion.

    Returns 200 on success.
    Returns 404 when the video_id does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, status, path FROM videos WHERE id=?", (video_id,)
    ).fetchone()

    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    video_path = PROJECT_ROOT / row["path"]

    # If the video is currently processing, stop it first.
    if row["status"] == "processing":
        with _state_lock:
            # Re-read status inside the lock to avoid TOCTOU.
            re_row = conn.execute(
                "SELECT status FROM videos WHERE id=?", (video_id,)
            ).fetchone()
            if re_row and re_row["status"] == "processing":
                _cancel_set.add(video_id)
                _delete_video_children(conn, video_id)
                conn.execute(
                    "UPDATE videos SET status='pending', error_message=NULL "
                    "WHERE id=?",
                    (video_id,),
                )
                conn.commit()

    # Delete ALL related data across every table that references videos.
    # Uses dynamic FK discovery so new tables (e.g. course_topics) are
    # automatically included — no manual enumeration needed.
    _delete_video_children(conn, video_id)
    conn.execute("DELETE FROM videos WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    # Remove the .mp4 file from disk
    try:
        if video_path.exists():
            video_path.unlink()
            push_sselog("[INFO]", f"视频 {video_id} 已删除（含文件）", video_id)
    except OSError as e:
        push_sselog("[INFO]", f"视频 {video_id} DB 已删除，文件删除失败: {e}", video_id)

    push_sselog("[INFO]", f"视频 {video_id} 已删除", video_id)
    return {"status": "ok", "video_id": video_id}


@app.post("/api/corpus/remerge/{video_id}")
async def remerge_video(video_id: int):
    """Clear paragraph merge results, keep ASR sentences, and push to queue.

    The worker detects existing asr_sentences and skips FFmpeg + Whisper,
    going straight to LLM paragraph merge.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, status FROM videos WHERE id=?", (video_id,)
    ).fetchone()

    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    conn.execute("BEGIN")
    try:
        # Must clear FK references BEFORE deleting parent rows
        conn.execute(
            "UPDATE asr_sentences SET paragraph_id=NULL WHERE video_id=?",
            (video_id,),
        )
        conn.execute(
            "DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,)
        )
        conn.execute(
            "UPDATE videos SET status='pending', error_message=NULL WHERE id=?",
            (video_id,),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    conn.close()

    push_sselog("[INFO]", f"视频 {video_id} 已重置为 re-merge，请手动点击 start", video_id)
    return {"status": "ok", "video_id": video_id}


@app.post("/api/corpus/reprocess/{video_id}")
async def reprocess_video(video_id: int):
    """Reset a video for re-processing.

    Clears asr_sentences and corpus_paragraphs, resets status to 'pending',
    and clears error_message.  Does NOT push to the processing queue —
    the user must manually click the start button.

    Returns 202 on success.
    Returns 404 when the video_id does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, status FROM videos WHERE id=?", (video_id,)
    ).fetchone()

    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    _delete_video_children(conn, video_id)
    conn.execute(
        "UPDATE videos SET status='pending', error_message=NULL WHERE id=?",
        (video_id,),
    )
    conn.commit()
    conn.close()

    push_sselog("[INFO]", f"视频 {video_id} 已重置为 pending，可重新处理", video_id)
    return JSONResponse(status_code=202, content={"status": "ok", "video_id": video_id})


@app.get("/api/stream/logs/corpus")
async def stream_logs(request: Request):
    """SSE endpoint: streams real-time pipeline log events to the frontend.

    Events are pushed by ``push_sselog()`` which the background worker calls
    at every key stage.  Each connected client receives every event.
    """

    my_queue: asyncio.Queue = asyncio.Queue()
    with _subscriber_lock:
        _subscriber_queues.append(my_queue)

    async def event_generator():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(my_queue.get(), timeout=30.0)
                except asyncio.TimeoutError:
                    # Periodic heartbeat so proxies don't drop the connection
                    yield ": heartbeat\n\n"
                    continue
                if payload is None:  # shutdown sentinel
                    break
                event_type = payload["category"].strip("[]").lower()
                yield f"event: {event_type}\n"
                yield f"data: {json.dumps(payload)}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            with _subscriber_lock:
                if my_queue in _subscriber_queues:
                    _subscriber_queues.remove(my_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/corpus/ollama/models")
async def get_ollama_models():
    """Proxy Ollama's /api/tags to list locally available models.

    Returns a sorted list of model names.  If Ollama is unreachable an
    empty list is returned so the frontend can fall back gracefully.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT value FROM config WHERE key='llm_endpoint'"
    ).fetchone()
    conn.close()
    endpoint = row["value"] if row else "http://localhost:11434"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{endpoint.rstrip('/')}/api/tags")
        if resp.status_code == 200:
            data = resp.json()
            models = sorted(
                m["name"] for m in data.get("models", [])
            )
            return {"models": models}
    except Exception:
        pass

    return {"models": []}


# ---------------------------------------------------------------------------
# 11-detail-and-video-stream-api
# ---------------------------------------------------------------------------


@app.get("/api/corpus/detail/{video_id}")
async def get_video_detail(video_id: int):
    """Return video metadata + nested paragraphs with sentences.

    Structure: { video_id, video_name, status,
                 paragraphs: [{ id, paragraph_index, start_time, end_time, text,
                                sentences: [{ id, sentence_index, start_time,
                                              end_time, text }] }] }

    Paragraphs are ordered by paragraph_index, sentences by sentence_index.
    Returns 404 when the video does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, name, status FROM videos WHERE id=?", (video_id,)
    ).fetchone()

    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    video_data = {
        "video_id": row["id"],
        "video_name": row["name"],
        "status": row["status"],
        "paragraphs": [],
    }

    # Query paragraphs ordered by paragraph_index
    paragraphs = conn.execute(
        """SELECT id, paragraph_index, start_time, end_time, text
           FROM corpus_paragraphs
           WHERE video_id=?
           ORDER BY paragraph_index""",
        (video_id,),
    ).fetchall()

    if paragraphs:
        # Normal path: LLM merge has completed, paragraphs exist
        for para in paragraphs:
            para_dict = {
                "id": para["id"],
                "paragraph_index": para["paragraph_index"],
                "start_time": para["start_time"],
                "end_time": para["end_time"],
                "text": para["text"],
                "sentences": [],
            }

            sentences = conn.execute(
                """SELECT id, sentence_index, start_time, end_time, text, gap_similarity
                   FROM asr_sentences
                   WHERE video_id=? AND paragraph_id=?
                   ORDER BY sentence_index""",
                (video_id, para["id"]),
            ).fetchall()

            for sent in sentences:
                para_dict["sentences"].append({
                    "id": sent["id"],
                    "sentence_index": sent["sentence_index"],
                    "start_time": sent["start_time"],
                    "end_time": sent["end_time"],
                    "text": sent["text"],
                    "gap_similarity": sent["gap_similarity"],
                })

            video_data["paragraphs"].append(para_dict)
    else:
        # Fallback: LLM merge hasn't run yet — return raw ASR sentences as a
        # single synthetic paragraph so the frontend can display them in real
        # time while the pipeline is still in progress.
        raw_sentences = conn.execute(
            """SELECT id, sentence_index, start_time, end_time, text, gap_similarity
               FROM asr_sentences
               WHERE video_id=? AND paragraph_id IS NULL
               ORDER BY sentence_index""",
            (video_id,),
        ).fetchall()

        if raw_sentences:
            # Synthesise a placeholder paragraph
            all_text = "".join(s["text"] for s in raw_sentences)
            para_start = raw_sentences[0]["start_time"]
            para_end = raw_sentences[-1]["end_time"]
            para_dict = {
                "id": 0,                     # placeholder — not in DB
                "paragraph_index": 0,
                "start_time": para_start,
                "end_time": para_end,
                "text": all_text,
                "sentences": [
                    {
                        "id": s["id"],
                        "sentence_index": s["sentence_index"],
                        "start_time": s["start_time"],
                        "end_time": s["end_time"],
                        "text": s["text"],
                        "gap_similarity": s["gap_similarity"],
                    }
                    for s in raw_sentences
                ],
            }
            video_data["paragraphs"].append(para_dict)

    conn.close()
    return video_data


@app.get("/api/corpus/video/{video_id}/file")
async def get_video_file(video_id: int, request: Request):
    """Stream the video file for the given video_id.

    Returns video/mp4 StreamingResponse.  Supports HTTP Range requests
    (206 Partial Content) so ``<video>`` elements can seek.
    Returns 404 when the video or its file does not exist.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, path FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    conn.close()

    if row is None:
        raise HTTPException(status_code=404, detail="Video not found")

    file_path = PROJECT_ROOT / row["path"]
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Video file not found on disk")

    file_size = file_path.stat().st_size
    content_type, _ = mimetypes.guess_type(str(file_path))
    if content_type is None:
        content_type = "video/mp4"

    range_header = request.headers.get("range")

    if range_header is not None:
        # Parse Range: bytes=START-END (END is optional)
        range_value = range_header.strip()
        if not range_value.startswith("bytes="):
            raise HTTPException(status_code=400, detail="Invalid Range header")

        byte_range = range_value[len("bytes="):]
        parts = byte_range.split("-", 1)
        try:
            range_start = int(parts[0]) if parts[0] else 0
            range_end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Range header")

        if range_start >= file_size:
            raise HTTPException(
                status_code=416, detail="Range Not Satisfiable"
            )

        range_end = min(range_end, file_size - 1)
        content_length = range_end - range_start + 1

        def ranged_file_iterator():
            with open(file_path, "rb") as f:
                f.seek(range_start)
                remaining = content_length
                chunk_size = 65536  # 64 KB chunks
                while remaining > 0:
                    read_size = min(chunk_size, remaining)
                    data = f.read(read_size)
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {range_start}-{range_end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_length),
        }
        return StreamingResponse(
            ranged_file_iterator(),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    # Full file response (200)
    def full_file_iterator():
        with open(file_path, "rb") as f:
            chunk_size = 65536  # 64 KB chunks
            while True:
                data = f.read(chunk_size)
                if not data:
                    break
                yield data

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
    }
    return StreamingResponse(
        full_file_iterator(),
        status_code=200,
        media_type=content_type,
        headers=headers,
    )


# ---------------------------------------------------------------------------
# 16-save-api-and-fab
# ---------------------------------------------------------------------------


@app.put("/api/corpus/save/{video_id}")
async def save_paragraphs(video_id: int, payload: list[dict]):
    """Save the full paragraph-sentence structure for a video.

    Accepts: [{ paragraph_index, sentences: [{ id, sentence_index,
              start_time, end_time, text }] }]

    In a single transaction:
    1. DELETE old corpus_paragraphs and asr_sentences for the video.
    2. INSERT new paragraphs with derived text/start_time/end_time.
    3. INSERT sentences with new paragraph_ids.
    4. Skip paragraphs with no sentences.

    Returns 200 with new paragraph/sentence id mappings.
    Returns 404 when the video does not exist.
    """
    conn = get_db(str(DB_PATH))

    # Verify video exists
    row = conn.execute(
        "SELECT id FROM videos WHERE id=?", (video_id,)
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Video not found")

    conn.execute("BEGIN")
    try:
        # 1. Delete old data
        conn.execute(
            "DELETE FROM asr_sentences WHERE video_id=?", (video_id,)
        )
        conn.execute(
            "DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,)
        )

        # 2. Insert new paragraphs and sentences
        result_paragraphs = []
        for para in payload:
            sentences = para.get("sentences", [])
            if not sentences:
                # Skip empty paragraphs
                continue

            para_index = para["paragraph_index"]

            # Derive paragraph text/times from sentences
            para_text = "".join(s["text"] for s in sentences)
            start_time = round(min(s["start_time"] for s in sentences), 2)
            end_time = round(max(s["end_time"] for s in sentences), 2)

            cursor = conn.execute(
                """INSERT INTO corpus_paragraphs
                   (video_id, paragraph_index, start_time, end_time, text)
                   VALUES (?, ?, ?, ?, ?)""",
                (video_id, para_index, start_time, end_time, para_text),
            )
            new_para_id = cursor.lastrowid

            # Insert sentences for this paragraph
            new_sentences = []
            for si, s in enumerate(sentences, start=1):
                cursor = conn.execute(
                    """INSERT INTO asr_sentences
                       (video_id, paragraph_id, sentence_index,
                        start_time, end_time, text)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        video_id,
                        new_para_id,
                        si,
                        round(s["start_time"], 2),
                        round(s["end_time"], 2),
                        s["text"],
                    ),
                )
                new_sentences.append({
                    "id": cursor.lastrowid,
                    "sentence_index": si,
                })

            result_paragraphs.append({
                "id": new_para_id,
                "paragraph_index": para_index,
                "sentences": new_sentences,
            })

        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise

    conn.close()
    return {"paragraphs": result_paragraphs}





# ---------------------------------------------------------------------------
# 教师 / 课程归属  (teacher → course → video)
# ---------------------------------------------------------------------------

# 教师与课程的可写字段白名单。与 VALID_CONFIG_KEYS 同样的思路：
# 未列出的字段一律忽略，避免前端多传的字段污染 SQL。
_TEACHER_FIELDS = ("name", "title", "affiliation", "email", "note")
_COURSE_FIELDS = ("name", "semester", "note")

# 教师聚合统计：课程数 / 视频数 / 段落数 / 总时长。
# 视频只有指派到该教师名下的课程才计入，未分类视频不属于任何教师。
_TEACHER_SELECT = """
    SELECT t.id, t.name, t.title, t.affiliation, t.email, t.note, t.created_at,
           (SELECT COUNT(*) FROM courses c
             WHERE c.teacher_id = t.id) AS course_count,
           (SELECT COUNT(*) FROM videos v
              JOIN courses c ON c.id = v.course_id
             WHERE c.teacher_id = t.id) AS video_count,
           (SELECT COUNT(*) FROM corpus_paragraphs cp
              JOIN videos v  ON v.id = cp.video_id
              JOIN courses c ON c.id = v.course_id
             WHERE c.teacher_id = t.id) AS para_count,
           (SELECT COALESCE(SUM(v.duration), 0) FROM videos v
              JOIN courses c ON c.id = v.course_id
             WHERE c.teacher_id = t.id) AS total_duration
      FROM teachers t
"""

_COURSE_SELECT = """
    SELECT c.id, c.teacher_id, c.name, c.semester, c.note, c.created_at,
           t.name AS teacher_name,
           (SELECT COUNT(*) FROM videos v
             WHERE v.course_id = c.id) AS video_count,
           (SELECT COUNT(*) FROM corpus_paragraphs cp
              JOIN videos v ON v.id = cp.video_id
             WHERE v.course_id = c.id) AS para_count,
           (SELECT COALESCE(SUM(v.duration), 0) FROM videos v
             WHERE v.course_id = c.id) AS total_duration
      FROM courses c
      JOIN teachers t ON t.id = c.teacher_id
"""


def _clean_fields(payload: dict, allowed: tuple[str, ...]) -> dict[str, str | None]:
    """Keep only *allowed* keys, trim strings, and map empty strings to NULL.

    Values that are not strings are coerced via ``str()`` so a stray number
    from the frontend can never reach SQLite as an unexpected type.
    """
    out: dict[str, str | None] = {}
    for key in allowed:
        if key not in payload:
            continue
        raw = payload[key]
        if raw is None:
            out[key] = None
            continue
        text = str(raw).strip()
        out[key] = text or None
    return out


@app.get("/api/corpus/teachers")
async def get_teachers():
    """List all teachers with aggregated course / video / paragraph stats."""
    conn = get_db(str(DB_PATH))
    rows = conn.execute(_TEACHER_SELECT + " ORDER BY t.name").fetchall()
    conn.close()
    return [dict(row) for row in rows]


@app.post("/api/corpus/teachers")
async def create_teacher(payload: dict):
    """Create a teacher.  ``name`` is required; all other fields optional."""
    fields = _clean_fields(payload, _TEACHER_FIELDS)
    if not fields.get("name"):
        raise HTTPException(status_code=400, detail="教师姓名不能为空")

    conn = get_db(str(DB_PATH))
    cursor = conn.execute(
        """INSERT INTO teachers (name, title, affiliation, email, note, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            fields["name"],
            fields.get("title"),
            fields.get("affiliation"),
            fields.get("email"),
            fields.get("note"),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    teacher_id = cursor.lastrowid
    conn.commit()
    row = conn.execute(
        _TEACHER_SELECT + " WHERE t.id = ?", (teacher_id,)
    ).fetchone()
    conn.close()
    return JSONResponse(status_code=201, content=dict(row))


@app.put("/api/corpus/teachers/{teacher_id}")
async def update_teacher(teacher_id: int, payload: dict):
    """Update a teacher.  Only the fields present in the payload are changed."""
    fields = _clean_fields(payload, _TEACHER_FIELDS)
    if "name" in fields and not fields["name"]:
        raise HTTPException(status_code=400, detail="教师姓名不能为空")
    if not fields:
        raise HTTPException(status_code=400, detail="没有可更新的字段")

    conn = get_db(str(DB_PATH))
    if conn.execute(
        "SELECT id FROM teachers WHERE id=?", (teacher_id,)
    ).fetchone() is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Teacher not found")

    assignments = ", ".join(f"{k}=?" for k in fields)
    conn.execute(
        f"UPDATE teachers SET {assignments} WHERE id=?",
        (*fields.values(), teacher_id),
    )
    conn.commit()
    row = conn.execute(
        _TEACHER_SELECT + " WHERE t.id = ?", (teacher_id,)
    ).fetchone()
    conn.close()
    return dict(row)


@app.delete("/api/corpus/teachers/{teacher_id}")
async def delete_teacher(teacher_id: int):
    """Delete a teacher and their courses.  Videos are NEVER deleted — they
    fall back to unassigned (``course_id = NULL``).

    FK order matters: clear the child references (videos → courses) before
    deleting the parent rows, otherwise SQLite raises a FK violation.
    """
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, name FROM teachers WHERE id=?", (teacher_id,)
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Teacher not found")

    conn.execute("BEGIN")
    try:
        cur = conn.execute(
            """UPDATE videos SET course_id=NULL
                WHERE course_id IN (SELECT id FROM courses WHERE teacher_id=?)""",
            (teacher_id,),
        )
        unassigned = cur.rowcount if cur.rowcount > 0 else 0
        cur = conn.execute("DELETE FROM courses WHERE teacher_id=?", (teacher_id,))
        removed_courses = cur.rowcount if cur.rowcount > 0 else 0
        conn.execute("DELETE FROM teachers WHERE id=?", (teacher_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    conn.close()

    push_sselog(
        "[INFO]",
        f"教师「{row['name']}」已删除（课程 {removed_courses} 门，"
        f"{unassigned} 个视频转为未分类）",
    )
    return {
        "status": "ok",
        "teacher_id": teacher_id,
        "courses_deleted": removed_courses,
        "videos_unassigned": unassigned,
    }


@app.get("/api/corpus/courses")
async def get_courses(teacher_id: int | None = None):
    """List courses, optionally filtered to one teacher."""
    conn = get_db(str(DB_PATH))
    if teacher_id is None:
        rows = conn.execute(
            _COURSE_SELECT + " ORDER BY t.name, c.name"
        ).fetchall()
    else:
        rows = conn.execute(
            _COURSE_SELECT + " WHERE c.teacher_id = ? ORDER BY c.name",
            (teacher_id,),
        ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


@app.post("/api/corpus/courses")
async def create_course(payload: dict):
    """Create a course under an existing teacher."""
    fields = _clean_fields(payload, _COURSE_FIELDS)
    if not fields.get("name"):
        raise HTTPException(status_code=400, detail="课程名不能为空")

    raw_teacher = payload.get("teacher_id")
    try:
        owner_id = int(raw_teacher)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="teacher_id 必须是整数")

    conn = get_db(str(DB_PATH))
    if conn.execute(
        "SELECT id FROM teachers WHERE id=?", (owner_id,)
    ).fetchone() is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Teacher not found")

    cursor = conn.execute(
        """INSERT INTO courses (teacher_id, name, semester, note, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (
            owner_id,
            fields["name"],
            fields.get("semester"),
            fields.get("note"),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    course_id = cursor.lastrowid
    conn.commit()
    row = conn.execute(_COURSE_SELECT + " WHERE c.id = ?", (course_id,)).fetchone()
    conn.close()
    return JSONResponse(status_code=201, content=dict(row))


@app.put("/api/corpus/courses/{course_id}")
async def update_course(course_id: int, payload: dict):
    """Update a course.  Passing ``teacher_id`` moves it to another teacher."""
    fields = _clean_fields(payload, _COURSE_FIELDS)
    if "name" in fields and not fields["name"]:
        raise HTTPException(status_code=400, detail="课程名不能为空")

    conn = get_db(str(DB_PATH))
    if conn.execute(
        "SELECT id FROM courses WHERE id=?", (course_id,)
    ).fetchone() is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Course not found")

    # Optional re-parenting to a different teacher.
    if payload.get("teacher_id") is not None:
        try:
            new_owner = int(payload["teacher_id"])
        except (TypeError, ValueError):
            conn.close()
            raise HTTPException(status_code=400, detail="teacher_id 必须是整数")
        if conn.execute(
            "SELECT id FROM teachers WHERE id=?", (new_owner,)
        ).fetchone() is None:
            conn.close()
            raise HTTPException(status_code=404, detail="Teacher not found")
        fields["teacher_id"] = new_owner

    if not fields:
        conn.close()
        raise HTTPException(status_code=400, detail="没有可更新的字段")

    assignments = ", ".join(f"{k}=?" for k in fields)
    conn.execute(
        f"UPDATE courses SET {assignments} WHERE id=?",
        (*fields.values(), course_id),
    )
    conn.commit()
    row = conn.execute(_COURSE_SELECT + " WHERE c.id = ?", (course_id,)).fetchone()
    conn.close()
    return dict(row)


@app.delete("/api/corpus/courses/{course_id}")
async def delete_course(course_id: int):
    """Delete a course.  Its videos fall back to unassigned, never deleted."""
    conn = get_db(str(DB_PATH))
    row = conn.execute(
        "SELECT id, name FROM courses WHERE id=?", (course_id,)
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Course not found")

    conn.execute("BEGIN")
    try:
        # Clear child references before deleting the parent row (FK order).
        cur = conn.execute(
            "UPDATE videos SET course_id=NULL WHERE course_id=?", (course_id,)
        )
        unassigned = cur.rowcount if cur.rowcount > 0 else 0
        conn.execute("DELETE FROM courses WHERE id=?", (course_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    conn.close()

    push_sselog(
        "[INFO]",
        f"课程「{row['name']}」已删除（{unassigned} 个视频转为未分类）",
    )
    return {
        "status": "ok",
        "course_id": course_id,
        "videos_unassigned": unassigned,
    }


@app.put("/api/corpus/videos/assign")
async def assign_videos(payload: dict):
    """Batch-assign videos to a course.

    Body: ``{"video_ids": [1, 2, 3], "course_id": 5}``.
    A ``course_id`` of ``null`` moves the videos back to unassigned.
    """
    raw_ids = payload.get("video_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise HTTPException(status_code=400, detail="video_ids 必须是非空数组")

    video_ids: list[int] = []
    for raw in raw_ids:
        try:
            video_ids.append(int(raw))
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400, detail=f"video_ids 含非整数元素: {raw!r}"
            )

    raw_course = payload.get("course_id")
    course_id: int | None
    if raw_course is None:
        course_id = None
    else:
        try:
            course_id = int(raw_course)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="course_id 必须是整数或 null")

    conn = get_db(str(DB_PATH))
    if course_id is not None and conn.execute(
        "SELECT id FROM courses WHERE id=?", (course_id,)
    ).fetchone() is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Course not found")

    placeholders = ",".join("?" * len(video_ids))
    conn.execute("BEGIN")
    try:
        cur = conn.execute(
            f"UPDATE videos SET course_id=? WHERE id IN ({placeholders})",
            (course_id, *video_ids),
        )
        assigned = cur.rowcount if cur.rowcount > 0 else 0
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    conn.close()

    return {"status": "ok", "assigned": assigned, "course_id": course_id}


# ---------------------------------------------------------------------------
# db-viewer: schema + table data
# ---------------------------------------------------------------------------


@app.get("/api/corpus/db-path")
async def get_db_path():
    """Return the absolute filesystem path of the SQLite database."""
    return {"absolute_path": str(DB_PATH.resolve())}


@app.get("/api/corpus/config-defaults")
async def get_config_defaults():
    """Serve the canonical config defaults from database.py.

    db-viewer renders these in its sidebar; serving them from the single
    source of truth means no frontend copy can silently go stale (the old
    hardcoded copy had drifted to 7 keys with an outdated prompt).
    """
    return {"defaults": [[k, v] for k, v in CONFIG_DEFAULTS]}


@app.get("/api/corpus/db-schema")
async def get_db_schema():
    """Return all user-table schemas (name, columns, foreign keys)."""
    conn = get_db(str(DB_PATH))
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    result = []
    for t in tables:
        tname = t["name"]
        cols = conn.execute(f"PRAGMA table_info(\"{tname}\")").fetchall()
        fks = conn.execute(f"PRAGMA foreign_key_list(\"{tname}\")").fetchall()
        result.append({
            "name": tname,
            "columns": [{"name": c["name"], "type": c["type"], "pk": bool(c["pk"]), "nn": bool(c["notnull"])} for c in cols],
            "foreign_keys": [{"from": f["from"], "table": f["table"], "to": f["to"]} for f in fks],
        })
    conn.close()
    return result


@app.get("/api/corpus/db-table/{table_name}")
async def get_db_table(table_name: str, limit: int = 100, offset: int = 0):
    """Return rows from a table (read-only, safe table names only)."""
    allowed = {"videos", "asr_sentences", "corpus_paragraphs", "config",
               "teachers", "courses"}
    if table_name not in allowed:
        raise HTTPException(status_code=400, detail=f"Table not allowed: {table_name}")
    conn = get_db(str(DB_PATH))
    conn.row_factory = None  # raw tuples for compact JSON
    rows = conn.execute(
        f"SELECT * FROM \"{table_name}\" LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    # Get column names.  row_factory was cleared above, so PRAGMA rows come
    # back as bare tuples — index by position (1 = name), not by key.
    cols = [c[1] for c in conn.execute(f"PRAGMA table_info(\"{table_name}\")").fetchall()]
    total = conn.execute(f"SELECT COUNT(*) FROM \"{table_name}\"").fetchone()[0]
    conn.close()
    return {"columns": cols, "rows": rows, "total": total, "limit": limit, "offset": offset}


@app.post("/api/corpus/db-table/_sql")
async def run_sql(request: Request):
    """Run any SQL statement. SELECT returns rows; INSERT/UPDATE/DELETE
    commits and returns rowcount; DDL commits and returns success."""
    body = await request.json()
    sql = (body.get("sql") or "").strip()
    if not sql:
        raise HTTPException(status_code=400, detail="Empty SQL")

    first_word = sql.split(maxsplit=1)[0].upper() if sql else ""
    is_read = first_word in ("SELECT", "WITH", "EXPLAIN", "PRAGMA", "DESCRIBE")

    conn = get_db(str(DB_PATH))
    conn.row_factory = None
    try:
        if is_read:
            cur = conn.execute(sql)
            cols = [c[0] for c in cur.description] if cur.description else []
            rows = cur.fetchall()
            conn.close()
            return {"type": "select", "columns": cols, "rows": rows, "total": len(rows)}
        else:
            cur = conn.execute(sql)
            conn.execute("COMMIT")
            rowcount = cur.rowcount if cur.rowcount >= 0 else 0
            conn.close()
            return {"type": "write", "affected": rowcount}
    except Exception as e:
        conn.close()
        raise HTTPException(status_code=400, detail=str(e))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000)
