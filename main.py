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
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # Will be mocked in tests

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None  # type: ignore[assignment]

from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

import mimetypes

from database import get_db, init_db

PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = PROJECT_ROOT / "corpus.db"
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


def push_sselog(category: str, message: str) -> None:
    """Thread-safe: broadcast a log event to every connected SSE client.

    May be called from any thread.  When called from outside the event-loop
    thread each ``asyncio.Queue.put`` is scheduled onto the loop via
    ``run_coroutine_threadsafe`` so the queue mutation stays single-threaded.
    """
    if _event_loop is None:
        return
    payload = {
        "category": category,
        "message": message,
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    }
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

# Whisper model cache — loaded once per config, reused across videos.
_whisper_model = None
_whisper_model_config = None

# Embedding model cache — loaded once, reused across videos.
_embedding_model = None


def _ensure_worker() -> None:
    """Start the singleton background worker thread exactly once."""
    global _worker_started
    with _worker_lock:
        if not _worker_started:
            t = threading.Thread(target=_worker_loop, daemon=True)
            t.start()
            _worker_started = True


def _get_whisper_model(conn):
    """Load (or reuse cached) Faster-Whisper model from config.

    Returns (model, language) tuple.  The model is cached globally and
    reloaded only when the relevant config keys change.
    """
    global _whisper_model, _whisper_model_config

    def _cfg(key, default):
        row = conn.execute(
            "SELECT value FROM config WHERE key=?", (key,)
        ).fetchone()
        return row["value"] if row else default

    model_size = _cfg("asr_model_size", "large-v3")
    device = _cfg("asr_device", "cuda")
    language = _cfg("asr_language", "auto")

    config_key = (model_size, device, language)

    if _whisper_model is None or _whisper_model_config != config_key:
        if WhisperModel is None:
            raise RuntimeError("faster_whisper is not installed")
        _whisper_model = WhisperModel(model_size, device=device)
        _whisper_model_config = config_key

    return _whisper_model, language


def _get_embedding_model():
    """Load (or reuse cached) sentence-transformers embedding model.

    Returns None when the package is not installed so callers can
    degrade gracefully.
    """
    global _embedding_model
    if _embedding_model is None and SentenceTransformer is not None:
        push_sselog("[LLM]", "加载 embedding 模型 paraphrase-multilingual-MiniLM-L12-v2…")
        _embedding_model = SentenceTransformer(
            "paraphrase-multilingual-MiniLM-L12-v2"
        )
    return _embedding_model


def _find_break_points(paragraph_sentences: list[dict]) -> list[int]:
    """Find natural break points within a paragraph using semantic
    similarity + time gap detection.

    Returns a list of split positions (sentence indices after which
    to split).  An empty list means no splits are needed.

    Falls back gracefully when the embedding model is unavailable.
    """
    if len(paragraph_sentences) < 2:
        return []

    model = _get_embedding_model()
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


def _run_whisper_asr(conn, video_id, wav_path):
    """Transcribe audio with Faster-Whisper and insert sentences.

    Uses an explicit transaction so that a mid-transcription failure
    leaves no partial rows in asr_sentences.

    Pushes real-time progress updates (25‥69 %) as each segment is
    transcribed so the frontend progress bar fills smoothly.
    """
    model, language = _get_whisper_model(conn)
    lang_param = None if language == "auto" else language

    segments, info = model.transcribe(
        str(wav_path), beam_size=5, language=lang_param
    )

    total_duration = info.duration
    last_progress = 25  # Whisper phase starts at 25 %

    conn.execute("BEGIN")
    try:
        for idx, segment in enumerate(segments, start=1):
            # Cancel check every 10 segments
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
                (video_id, idx, round(segment.start, 2), round(segment.end, 2), segment.text),
            )
            # Real-time progress: map segment.end → 25‥69 %
            if total_duration > 0:
                whisper_pct = segment.end / total_duration
                overall = 25 + int(whisper_pct * 44)
                if overall > last_progress and overall < 70:
                    push_sselog("[PROGRESS]", str(overall))
                    last_progress = overall
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _validate_llm_response(groups, total_sentences: int) -> list[dict]:
    """Validate and auto-repair LLM paragraph merge response.

    Checks structure, removes out-of-range / duplicate indices, and
    appends any missing sentences as standalone paragraphs so the
    pipeline never fails because of a few dropped sentences.

    Returns the (possibly repaired) groups list.
    """
    if not isinstance(groups, list):
        raise RuntimeError(
            f"LLM 返回格式错误：期望 JSON 数组，实际收到 {type(groups).__name__}"
        )

    seen: set[int] = set()
    cleaned: list[dict] = []
    for group in groups:
        if not isinstance(group, dict):
            raise RuntimeError(
                f"LLM 返回格式错误：数组中元素应为对象，实际收到 {type(group).__name__}"
            )
        if "paragraph_index" not in group or "sentence_indices" not in group:
            raise RuntimeError(
                f"LLM 返回格式错误：缺少必要字段 paragraph_index / sentence_indices: {group}"
            )
        indices = group["sentence_indices"]
        if not isinstance(indices, list):
            raise RuntimeError(
                f"LLM 返回格式错误：sentence_indices 应为数组: {group['sentence_indices']}"
            )

        kept: list[int] = []
        for si in indices:
            if not isinstance(si, int):
                continue  # skip non-integer garbage
            if si < 1 or si > total_sentences:
                continue  # skip out-of-range
            if si in seen:
                continue  # skip duplicates (first occurrence wins)
            seen.add(si)
            kept.append(si)

        if kept:
            cleaned.append({**group, "sentence_indices": kept})

    # Auto-repair: append each missing sentence as a standalone paragraph
    missing = sorted(set(range(1, total_sentences + 1)) - seen)
    if missing:
        next_idx = max((g["paragraph_index"] for g in cleaned), default=0) + 1
        for si in missing:
            cleaned.append(
                {"paragraph_index": next_idx, "sentence_indices": [si]}
            )
            next_idx += 1
        push_sselog(
            "[LLM]",
            f"自动修复：LLM 遗漏 {len(missing)} 句 → 已补为独立段落 "
            f"(sentence_index: {missing[:10]}{'…' if len(missing) > 10 else ''})",
        )

    return cleaned


def _run_llm_paragraph_merge(conn, video_id: int) -> None:
    """Call Ollama API to semantically merge ASR sentences into paragraphs.

    Auto-chunks the input when the sentence payload exceeds the model's
    context window (32K tokens for qwen2.5).  Each chunk is sent
    independently and the results are merged.
    """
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
    payload_json = json.dumps(sentences_payload, ensure_ascii=False)

    # --- Chunking: split if payload exceeds ~10K tokens (30K chars) ---------
    # Conservative: qwen2.5 has 32K context; we target 10K input per chunk
    # to leave plenty of headroom for the model to think + output.
    MAX_PAYLOAD_CHARS = 30000
    system_msg = (
        "Output ONLY a JSON array, nothing else. "
        "只输出 JSON 数组，不要任何其他内容。"
    )

    def _call_llm_chunk(payload_str, label):
        # Retry loop: up to 3 attempts per chunk
        last_error = None
        for attempt in range(1, 4):
            full_prompt = prompt_template + "\n\n" + payload_str
            tag = f"{label}" if attempt == 1 else f"{label} (重试 {attempt-1})"
            push_sselog("[LLM]", f"{tag} 调用 {model_name}...")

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
                                        push_sselog("[INFO]", f"{tag} 已取消")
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
                                push_sselog(
                                    "[LLM]",
                                    f"{tag} generating... {token_count} tokens",
                                )
                                last_push = token_count

            except httpx.HTTPError as exc:
                last_error = RuntimeError(f"Ollama API call failed: {exc}")
                push_sselog("[LLM]", f"{tag} HTTP error, will retry...")
                continue

            content = "".join(content_parts)
            push_sselog("[LLM]", f"{tag} total {token_count} tokens")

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
                push_sselog("[LLM]", f"{tag} 解析失败，重试…")

        raise last_error  # type: ignore[misc]

    # Single chunk if it fits; otherwise split at sentence boundaries
    if len(payload_json) <= MAX_PAYLOAD_CHARS:
        groups = _call_llm_chunk(payload_json, "")
        if groups is None:
            return  # cancelled
        push_sselog("[PROGRESS]", "80")
    else:
        # Split into chunks that each fit within MAX_PAYLOAD_CHARS
        chunks = []
        current = "["
        for sp in sentences_payload:
            entry = json.dumps(sp, ensure_ascii=False)
            if len(current) + len(entry) + 2 > MAX_PAYLOAD_CHARS and current != "[":
                chunks.append(current + "\n]")
                current = "[" + entry
            else:
                if current == "[":
                    current += entry
                else:
                    current += "," + entry
        if current != "[":
            chunks.append(current + "\n]")

        push_sselog("[LLM]", f"input too long ({total} sentences), split into {len(chunks)} chunks...")
        all_groups = []
        para_offset = 0
        for i, chunk_str in enumerate(chunks):
            chunk_groups = _call_llm_chunk(chunk_str, f"Chunk {i+1}/{len(chunks)}")
            if chunk_groups is None:
                return  # cancelled — caller handles cleanup
            max_idx = 0
            for g in chunk_groups:
                g["paragraph_index"] += para_offset
                if g["paragraph_index"] > max_idx:
                    max_idx = g["paragraph_index"]
            para_offset = max_idx
            all_groups.extend(chunk_groups)
            pct = 75 + (i + 1) * 5 // len(chunks)
            push_sselog("[PROGRESS]", str(pct))
        groups = all_groups

    # --- Cancel check -------------------------------------------------------
    with _state_lock:
        if video_id in _cancel_set:
            return

    # --- Validate & auto-repair --------------------------------------------
    groups = _validate_llm_response(groups, total)

    # --- Semantic break-point refinement ------------------------------------
    # For each paragraph, check if there are natural sub-breaks using
    # embedding similarity + time gap.  LLM does the coarse grouping;
    # embedding model does the fine splitting.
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
        breaks = _find_break_points(para_sentences)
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
        push_sselog("[LLM]", f"语义精修：找到 {split_count} 个自然断点")

    push_sselog("[LLM]", f"parsed {len(groups)} paragraphs")
    push_sselog("[PROGRESS]", "82")
    push_sselog("[LLM]", f"merge 50% - {len(groups)} paragraphs")
    push_sselog("[PROGRESS]", "85")

    # --- Transaction: persist paragraphs ----------------------------------
    conn.execute("BEGIN")
    try:
        for group in groups:
            para_idx = group["paragraph_index"]
            indices = group["sentence_indices"]

            group_sentences = [
                s for s in sentences
                if s["sentence_index"] in indices
            ]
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

    push_sselog("[LLM]", f"merge 100% - {len(groups)} paragraphs")
    push_sselog("[DONE]", f"paragraph merge done: {len(groups)} paragraphs")
    push_sselog("[PROGRESS]", "100")

def _process_video_task(video_id: int) -> None:
    """Run the processing pipeline for one video: FFmpeg + Whisper ASR + LLM merge.

    Status transitions: pending/failed -> processing -> done (success) or
    failed (exception / non-zero return code).  On success the .wav file is
    removed; on failure it is preserved for troubleshooting.

    Log events are pushed to the SSE stream at every key stage so the
    frontend console can show real-time progress.
    """
    conn = get_db(str(DB_PATH))
    wav_path = None
    try:
        # --- Transition to processing ----------------------------------------
        push_sselog("[INFO]", "开始提取视频音频轨… ffmpeg -i input.mp4 -ac 1 -ar 16000")
        push_sselog("[PROGRESS]", "5")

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

        # --- Prepare output directory ----------------------------------------
        tmp_dir = PROJECT_ROOT / "tmp"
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
        push_sselog("[INFO]", f"音频提取完成，文件大小 {wav_size_mb:.1f}MB")
        push_sselog("[PROGRESS]", "20")

        # ---- ASR phase: Faster-Whisper transcription -------------------------
        push_sselog("[ASR]", "加载 Faster-Whisper 模型…")
        push_sselog("[PROGRESS]", "25")
        _run_whisper_asr(conn, video_id, wav_path)
        push_sselog("[PROGRESS]", "70")
        push_sselog("[DONE]", "Whisper 转写完成 → asr_sentences")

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

    except Exception as exc:
        # Push full traceback to SSE console
        push_sselog("[ERROR]", tb_module.format_exc())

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

    # --- Startup recovery: queue all pending videos ---------------------------
    conn = get_db(str(DB_PATH))
    pending_rows = conn.execute(
        "SELECT id FROM videos WHERE status='pending' ORDER BY id"
    ).fetchall()
    conn.close()
    for r in pending_rows:
        _task_queue.put(r["id"])
    if pending_rows:
        push_sselog("[INFO]", f"启动恢复：{len(pending_rows)} 个 pending 视频已入队")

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
    "llm_endpoint",
    "llm_model",
    "llm_temperature",
    "llm_prompt",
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
    return FileResponse(str(DB_PATH), media_type="application/octet-stream")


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
                  (SELECT COUNT(*) FROM corpus_paragraphs
                   WHERE video_id = v.id) AS para_count,
                  (SELECT COUNT(*) FROM asr_sentences
                   WHERE video_id = v.id) AS asr_count
           FROM videos v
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
async def upload_video(file: UploadFile = File(...)):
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
    storage_dir = PROJECT_ROOT / (row["value"] if row else "./videos")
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

    # --- Insert into videos table -------------------------------------------
    uploaded_at = datetime.now(timezone.utc).isoformat()
    # Path stored relative to PROJECT_ROOT so test assertions work
    rel_path = str(dest_path.relative_to(PROJECT_ROOT)).replace(os.sep, "/")
    cursor = conn.execute(
        """INSERT INTO videos (name, path, duration, file_size, status,
           error_message, uploaded_at)
           VALUES (?, ?, ?, ?, 'pending', NULL, ?)""",
        (file.filename, rel_path, duration, file_size, uploaded_at),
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

    push_sselog("[INFO]", f"视频 {video_id} 处理已中止，状态重置为 pending")
    return {"status": "ok", "video_id": video_id}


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
                conn.execute(
                    "DELETE FROM asr_sentences WHERE video_id=?", (video_id,)
                )
                conn.execute(
                    "DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,)
                )
                conn.execute(
                    "UPDATE videos SET status='pending', error_message=NULL "
                    "WHERE id=?",
                    (video_id,),
                )
                conn.commit()

    # Delete related data rows: asr_sentences first (FK to corpus_paragraphs),
    # then corpus_paragraphs (FK to videos), then videos.
    conn.execute("DELETE FROM asr_sentences WHERE video_id=?", (video_id,))
    conn.execute("DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,))
    conn.execute("DELETE FROM videos WHERE id=?", (video_id,))
    conn.commit()
    conn.close()

    # Remove the .mp4 file from disk (non-fatal: file may be locked by the
    # streaming endpoint; stale files can be cleaned manually).
    try:
        if video_path.exists():
            video_path.unlink()
    except OSError:
        pass

    push_sselog("[INFO]", f"视频 {video_id} 已删除")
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

    conn.execute("DELETE FROM asr_sentences WHERE video_id=?", (video_id,))
    conn.execute("DELETE FROM corpus_paragraphs WHERE video_id=?", (video_id,))
    conn.execute(
        "UPDATE videos SET status='pending', error_message=NULL WHERE id=?",
        (video_id,),
    )
    conn.commit()
    conn.close()

    push_sselog("[INFO]", f"视频 {video_id} 已重置为 pending，可重新处理")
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
                """SELECT id, sentence_index, start_time, end_time, text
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
                })

            video_data["paragraphs"].append(para_dict)
    else:
        # Fallback: LLM merge hasn't run yet — return raw ASR sentences as a
        # single synthetic paragraph so the frontend can display them in real
        # time while the pipeline is still in progress.
        raw_sentences = conn.execute(
            """SELECT id, sentence_index, start_time, end_time, text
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
# db-viewer: schema + table data
# ---------------------------------------------------------------------------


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
    allowed = {"videos", "asr_sentences", "corpus_paragraphs", "config"}
    if table_name not in allowed:
        raise HTTPException(status_code=400, detail=f"Table not allowed: {table_name}")
    conn = get_db(str(DB_PATH))
    conn.row_factory = None  # raw tuples for compact JSON
    rows = conn.execute(
        f"SELECT * FROM \"{table_name}\" LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    # Get column names
    cols = [c["name"] for c in conn.execute(f"PRAGMA table_info(\"{table_name}\")").fetchall()]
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
