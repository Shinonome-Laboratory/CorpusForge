"""SQLite database initialization: tables and default config values."""

import sqlite3

# 默认 LLM 段落聚合提示词（最简版：粗分组，精修交给 embedding+gap）
_LLM_DEFAULT_PROMPT = (
    "Group the ASR sentences below into paragraphs by topic coherence.\n"
    "Consecutive sentences on the same topic -> merge.\n"
    "Topic shift -> split.\n"
    "\n"
    "Output ONLY a JSON array. No other text.\n"
    "Format: [{\"paragraph_index\":1,\"sentence_indices\":[1,2]},...]\n"
    "\n"
    "ASR sentences:"
)

CONFIG_DEFAULTS = [
    ("asr_model_size", "medium"),
    ("asr_device", "auto"),
    ("asr_language", "auto"),
    ("llm_endpoint", "http://localhost:11434"),
    ("llm_model", "qwen2.5:14b-instruct"),
    ("llm_temperature", "0.0"),
    ("llm_prompt", _LLM_DEFAULT_PROMPT),
    ("video_storage_path", "./videos/"),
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
    conn.executemany(
        "INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)",
        CONFIG_DEFAULTS,
    )
    conn.commit()
    conn.close()
