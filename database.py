"""SQLite database initialization: tables and default config values."""

import sqlite3

# 默认 LLM 段落聚合提示词（断点模式：LLM 只输出段落起始位置，代码推导分组）
_LLM_DEFAULT_PROMPT = (
    "Below is a spoken transcript split into ASR sentences.  For EACH\n"
    "sentence, decide whether it can stand ALONE as a complete Minimal\n"
    "Idea Unit (MIU) — a self-contained thought.\n"
    "\n"
    "A sentence CAN stand alone when it has a clear subject + predicate\n"
    "and expresses a whole point without needing another sentence to\n"
    "finish it.  Most sentences in a lecture meet this bar.\n"
    "\n"
    "A sentence CANNOT stand alone when it is:\n"
    "- A fragment cut mid-clause (\"So back in the days,\" → needs \"each\n"
    "  vendor had their own protocols\" to be complete).\n"
    "- A question whose answer is the next sentence.\n"
    "- Ending mid-thought with \"and\", \"but\", \"so\", \"because\" — the\n"
    "  next sentence is the rest of the SAME clause.\n"
    "\n"
    "RULES for building the output list:\n"
    "- Sentence 1 always starts the first MIU.\n"
    "- For each subsequent sentence N:\n"
    "    If N can stand ALONE → N starts a NEW MIU.\n"
    "    If N CANNOT stand alone → N belongs to the SAME MIU as N-1.\n"
    "\n"
    "Output the sentence_index of every sentence that starts a new MIU.\n"
    "Output ONLY a JSON array of integers. No other text.\n"
    "\n"
    "ASR sentences:"
)

CONFIG_DEFAULTS = [
    ("asr_model_size", "medium"),
    ("asr_device", "auto"),
    ("asr_language", "auto"),
    ("asr_batch_size", "32"),
    ("asr_vad_silence", "0.5"),
    ("asr_engine", "whisperx"),
    ("asr_word_align", "false"),
    ("asr_beam_size", "5"),
    ("asr_vad_filter", "false"),
    ("asr_num_workers", "1"),
    ("llm_endpoint", "http://localhost:11434"),
    ("llm_model", "qwen2.5:14b-instruct"),
    ("llm_temperature", "0.0"),
    ("llm_prompt", _LLM_DEFAULT_PROMPT),
    ("llm_merge_mode", "llm"),
    ("llm_embedding_model", "paraphrase-multilingual-MiniLM-L12-v2"),
    ("llm_embedding_threshold", "30"),
    ("llm_embedding_strategy", "stddev"),
    ("video_storage_path", "../00-data/uploadvideo/"),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS videos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    path            TEXT    NOT NULL,
    duration        REAL,
    file_size       INTEGER,
    status          TEXT    NOT NULL DEFAULT 'pending',
    error_message   TEXT,
    uploaded_at     TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asr_sentences (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id        INTEGER NOT NULL,
    paragraph_id    INTEGER,
    sentence_index  INTEGER NOT NULL,
    start_time      REAL    NOT NULL,
    end_time        REAL    NOT NULL,
    text            TEXT    NOT NULL,
    gap_similarity  REAL,
    FOREIGN KEY (video_id)     REFERENCES videos(id),
    FOREIGN KEY (paragraph_id) REFERENCES corpus_paragraphs(id)
);

CREATE TABLE IF NOT EXISTS corpus_paragraphs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id        INTEGER NOT NULL,
    paragraph_index INTEGER NOT NULL,
    start_time      REAL    NOT NULL,
    end_time        REAL    NOT NULL,
    text            TEXT    NOT NULL,
    FOREIGN KEY (video_id) REFERENCES videos(id)
);
"""


def get_db(db_path: str) -> sqlite3.Connection:
    """Return a read-write connection with FK and WAL pragmas set."""
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(db_path: str) -> None:
    """Create tables (if not exists) and seed default config values."""
    conn = sqlite3.connect(db_path)
    # Enforce FK constraints and use WAL for better concurrency.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA_SQL)
    # Migration: add gap_similarity column to existing asr_sentences tables
    try:
        conn.execute("ALTER TABLE asr_sentences ADD COLUMN gap_similarity REAL")
    except sqlite3.OperationalError:
        pass  # column already exists
    conn.executemany(
        "INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)",
        CONFIG_DEFAULTS,
    )
    conn.commit()
    conn.close()
