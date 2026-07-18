"""Tests for 19-teacher-course-attribution.

Covers the teacher → course → video attribution layer:
schema, CRUD, batch assignment, and the cascade rules that guarantee
videos are never destroyed when a course or teacher is deleted.
"""

import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DB_PATH = PROJECT_ROOT / "../00-data/corpus_test.db"


@pytest.fixture(autouse=True)
def clean_db():
    """Start each test from an empty dataset.

    Truncating beats deleting the file: on Windows the .db is often still
    locked by a previous test module's TestClient, and a swallowed
    PermissionError would silently leave this test running against another
    file's leftover rows.  Order follows the FK chain child → parent.
    """
    from database import get_db, init_db

    init_db(str(DB_PATH))  # idempotent; guarantees the tables exist
    conn = get_db(str(DB_PATH))
    for table in ("asr_sentences", "corpus_paragraphs", "videos",
                  "courses", "teachers"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from main import app

    with TestClient(app) as tc:
        yield tc


def _seed_video(name="lecture.mp4", duration=600.0, status="done",
                course_id=None, paragraphs=0):
    """Insert a video row directly (no upload / ffmpeg needed) and return its id."""
    from database import get_db

    conn = get_db(str(DB_PATH))
    vid = conn.execute(
        """INSERT INTO videos (name, path, duration, file_size, status,
           error_message, uploaded_at, course_id)
           VALUES (?, ?, ?, ?, ?, NULL, ?, ?)""",
        (name, f"../00-data/uploadvideo/{name}", duration, 1000, status,
         "2026-07-19T00:00:00Z", course_id),
    ).lastrowid
    for i in range(1, paragraphs + 1):
        conn.execute(
            """INSERT INTO corpus_paragraphs (video_id, paragraph_index,
               start_time, end_time, text) VALUES (?, ?, ?, ?, ?)""",
            (vid, i, (i - 1) * 10.0, i * 10.0, f"para {i}"),
        )
    conn.commit()
    conn.close()
    return vid


def _mk_teacher(client, name="长谷川", **extra):
    payload = {"name": name}
    payload.update(extra)
    resp = client.post("/api/corpus/teachers", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _mk_course(client, teacher_id, name="机器学习", **extra):
    payload = {"teacher_id": teacher_id, "name": name}
    payload.update(extra)
    resp = client.post("/api/corpus/courses", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def test_teacher_and_course_tables_created(client):
    """lifespan creates the two new tables."""
    _ = client.get("/")
    conn = sqlite3.connect(str(DB_PATH))
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    conn.close()
    assert "teachers" in tables
    assert "courses" in tables


def test_videos_has_course_id_column(client):
    """The videos table gains a nullable course_id foreign key."""
    _ = client.get("/")
    conn = sqlite3.connect(str(DB_PATH))
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(videos)").fetchall()}
    conn.close()
    assert "course_id" in cols
    # notnull flag must be 0 — unassigned videos rely on NULL
    assert cols["course_id"][3] == 0


def test_course_id_migration_is_idempotent(client):
    """Running init_db twice on an existing DB must not raise."""
    from database import init_db

    _ = client.get("/")
    init_db(str(DB_PATH))
    init_db(str(DB_PATH))  # would raise "duplicate column" if unguarded


def test_upgrades_a_legacy_db_without_course_id(tmp_path):
    """Regression: upgrading a pre-existing DB whose videos table predates
    course_id must succeed.

    CREATE TABLE IF NOT EXISTS is a no-op on such a DB, so anything in
    SCHEMA_SQL that references videos.course_id (e.g. an index) would blow up
    with "no such column" — the column only appears after the ALTER migration.
    Build the old schema by hand and upgrade it.
    """
    import sqlite3

    from database import init_db

    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy))
    conn.executescript(
        """
        CREATE TABLE videos (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            path          TEXT NOT NULL,
            duration      REAL,
            file_size     INTEGER,
            status        TEXT NOT NULL DEFAULT 'pending',
            error_message TEXT,
            uploaded_at   TEXT NOT NULL
        );
        CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """
    )
    conn.execute(
        "INSERT INTO videos (name, path, uploaded_at) VALUES ('old.mp4','p',?)",
        ("2026-01-01T00:00:00Z",),
    )
    conn.commit()
    conn.close()

    init_db(str(legacy))   # must not raise
    init_db(str(legacy))   # and must stay idempotent

    conn = sqlite3.connect(str(legacy))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(videos)")}
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    row = conn.execute("SELECT name, course_id FROM videos").fetchone()
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    conn.close()

    assert "course_id" in cols
    assert {"teachers", "courses"} <= tables
    assert row == ("old.mp4", None), "existing rows become unassigned, not lost"
    assert violations == []


# ---------------------------------------------------------------------------
# Teacher CRUD
# ---------------------------------------------------------------------------

def test_create_teacher_returns_201_with_stats(client):
    resp = client.post("/api/corpus/teachers", json={
        "name": "长谷川", "title": "教授", "affiliation": "情報学部"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "长谷川"
    assert body["title"] == "教授"
    assert body["course_count"] == 0
    assert body["video_count"] == 0


def test_create_teacher_rejects_blank_name(client):
    assert client.post("/api/corpus/teachers", json={"name": "   "}).status_code == 400
    assert client.post("/api/corpus/teachers", json={}).status_code == 400


def test_blank_optional_fields_become_null(client):
    """Empty strings are stored as NULL, not as ''."""
    tid = _mk_teacher(client, "白井", title="", email="")
    row = [t for t in client.get("/api/corpus/teachers").json() if t["id"] == tid][0]
    assert row["title"] is None
    assert row["email"] is None


def test_list_teachers_sorted_and_complete(client):
    _mk_teacher(client, "长谷川")
    _mk_teacher(client, "白井")
    body = client.get("/api/corpus/teachers").json()
    assert len(body) == 2
    assert {t["name"] for t in body} == {"长谷川", "白井"}


def test_update_teacher_partial(client):
    tid = _mk_teacher(client, "长谷川", title="准教授")
    resp = client.put(f"/api/corpus/teachers/{tid}", json={"title": "教授"})
    assert resp.status_code == 200
    assert resp.json()["title"] == "教授"
    assert resp.json()["name"] == "长谷川"  # untouched


def test_update_teacher_rejects_blank_name(client):
    tid = _mk_teacher(client)
    assert client.put(f"/api/corpus/teachers/{tid}", json={"name": ""}).status_code == 400


def test_teacher_404s(client):
    assert client.put("/api/corpus/teachers/9999", json={"name": "x"}).status_code == 404
    assert client.delete("/api/corpus/teachers/9999").status_code == 404


# ---------------------------------------------------------------------------
# Course CRUD
# ---------------------------------------------------------------------------

def test_create_course_joins_teacher_name(client):
    tid = _mk_teacher(client, "长谷川")
    resp = client.post("/api/corpus/courses",
                       json={"teacher_id": tid, "name": "机器学习", "semester": "2026春"})
    assert resp.status_code == 201
    assert resp.json()["teacher_name"] == "长谷川"
    assert resp.json()["semester"] == "2026春"


def test_create_course_validates_teacher_and_name(client):
    tid = _mk_teacher(client)
    assert client.post("/api/corpus/courses",
                       json={"teacher_id": 9999, "name": "x"}).status_code == 404
    assert client.post("/api/corpus/courses",
                       json={"teacher_id": tid, "name": ""}).status_code == 400
    assert client.post("/api/corpus/courses",
                       json={"teacher_id": "abc", "name": "x"}).status_code == 400


def test_list_courses_filtered_by_teacher(client):
    t1 = _mk_teacher(client, "长谷川")
    t2 = _mk_teacher(client, "白井")
    _mk_course(client, t1, "机器学习")
    _mk_course(client, t1, "深度学习")
    _mk_course(client, t2, "自然语言处理")

    assert len(client.get("/api/corpus/courses").json()) == 3
    only_t1 = client.get(f"/api/corpus/courses?teacher_id={t1}").json()
    assert {c["name"] for c in only_t1} == {"机器学习", "深度学习"}


def test_update_course_can_reparent_to_another_teacher(client):
    t1 = _mk_teacher(client, "长谷川")
    t2 = _mk_teacher(client, "白井")
    cid = _mk_course(client, t1, "机器学习")

    resp = client.put(f"/api/corpus/courses/{cid}", json={"teacher_id": t2})
    assert resp.status_code == 200
    assert resp.json()["teacher_name"] == "白井"


def test_update_course_rejects_unknown_teacher(client):
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    assert client.put(f"/api/corpus/courses/{cid}",
                      json={"teacher_id": 9999}).status_code == 404


# ---------------------------------------------------------------------------
# Aggregated statistics
# ---------------------------------------------------------------------------

def test_teacher_stats_aggregate_across_courses(client):
    tid = _mk_teacher(client, "长谷川")
    c1 = _mk_course(client, tid, "机器学习")
    c2 = _mk_course(client, tid, "深度学习")
    _seed_video("a.mp4", duration=100.0, course_id=c1, paragraphs=3)
    _seed_video("b.mp4", duration=200.0, course_id=c1, paragraphs=2)
    _seed_video("c.mp4", duration=300.0, course_id=c2, paragraphs=5)

    row = client.get("/api/corpus/teachers").json()[0]
    assert row["course_count"] == 2
    assert row["video_count"] == 3
    assert row["para_count"] == 10
    assert row["total_duration"] == pytest.approx(600.0)


def test_unassigned_videos_excluded_from_teacher_stats(client):
    tid = _mk_teacher(client, "长谷川")
    cid = _mk_course(client, tid)
    _seed_video("assigned.mp4", duration=100.0, course_id=cid, paragraphs=4)
    _seed_video("orphan.mp4", duration=999.0, course_id=None, paragraphs=99)

    row = client.get("/api/corpus/teachers").json()[0]
    assert row["video_count"] == 1
    assert row["para_count"] == 4
    assert row["total_duration"] == pytest.approx(100.0)


def test_videos_endpoint_exposes_attribution(client):
    tid = _mk_teacher(client, "长谷川")
    cid = _mk_course(client, tid, "机器学习")
    assigned = _seed_video("a.mp4", course_id=cid)
    orphan = _seed_video("b.mp4", course_id=None)

    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[assigned]["course_name"] == "机器学习"
    assert by_id[assigned]["teacher_name"] == "长谷川"
    assert by_id[assigned]["course_id"] == cid
    assert by_id[orphan]["course_id"] is None
    assert by_id[orphan]["course_name"] is None
    assert by_id[orphan]["teacher_name"] is None


# ---------------------------------------------------------------------------
# Batch assignment
# ---------------------------------------------------------------------------

def test_assign_videos_to_course(client):
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    v1, v2 = _seed_video("a.mp4"), _seed_video("b.mp4")

    resp = client.put("/api/corpus/videos/assign",
                      json={"video_ids": [v1, v2], "course_id": cid})
    assert resp.status_code == 200
    assert resp.json()["assigned"] == 2

    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[v1]["course_id"] == cid
    assert by_id[v2]["course_id"] == cid


def test_assign_null_course_unassigns(client):
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    vid = _seed_video("a.mp4", course_id=cid)

    resp = client.put("/api/corpus/videos/assign",
                      json={"video_ids": [vid], "course_id": None})
    assert resp.status_code == 200
    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[vid]["course_id"] is None


def test_assign_validates_payload(client):
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    vid = _seed_video()

    assert client.put("/api/corpus/videos/assign",
                      json={"video_ids": [], "course_id": cid}).status_code == 400
    assert client.put("/api/corpus/videos/assign",
                      json={"video_ids": "nope", "course_id": cid}).status_code == 400
    assert client.put("/api/corpus/videos/assign",
                      json={"video_ids": ["abc"], "course_id": cid}).status_code == 400
    assert client.put("/api/corpus/videos/assign",
                      json={"video_ids": [vid], "course_id": 9999}).status_code == 404


# ---------------------------------------------------------------------------
# Cascade rules — videos must survive
# ---------------------------------------------------------------------------

def test_deleting_course_unassigns_videos_but_keeps_them(client):
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    v1 = _seed_video("a.mp4", course_id=cid, paragraphs=3)
    v2 = _seed_video("b.mp4", course_id=cid, paragraphs=2)

    resp = client.delete(f"/api/corpus/courses/{cid}")
    assert resp.status_code == 200
    assert resp.json()["videos_unassigned"] == 2

    videos = client.get("/api/corpus/videos").json()
    assert len(videos) == 2, "videos must never be deleted with their course"
    assert all(v["course_id"] is None for v in videos)
    # Paragraph data is untouched
    assert {v["id"]: v["para_count"] for v in videos} == {v1: 3, v2: 2}


def test_deleting_teacher_removes_courses_and_frees_videos(client):
    tid = _mk_teacher(client, "长谷川")
    c1 = _mk_course(client, tid, "机器学习")
    c2 = _mk_course(client, tid, "深度学习")
    _seed_video("a.mp4", course_id=c1, paragraphs=1)
    _seed_video("b.mp4", course_id=c2, paragraphs=1)

    resp = client.delete(f"/api/corpus/teachers/{tid}")
    assert resp.status_code == 200
    assert resp.json()["courses_deleted"] == 2
    assert resp.json()["videos_unassigned"] == 2

    assert client.get("/api/corpus/teachers").json() == []
    assert client.get("/api/corpus/courses").json() == []
    videos = client.get("/api/corpus/videos").json()
    assert len(videos) == 2
    assert all(v["course_id"] is None for v in videos)


def test_deleting_teacher_leaves_other_teachers_untouched(client):
    t1 = _mk_teacher(client, "长谷川")
    t2 = _mk_teacher(client, "白井")
    c1 = _mk_course(client, t1, "机器学习")
    c2 = _mk_course(client, t2, "自然语言处理")
    _seed_video("a.mp4", course_id=c1)
    keep = _seed_video("b.mp4", course_id=c2)

    client.delete(f"/api/corpus/teachers/{t1}")

    remaining = client.get("/api/corpus/courses").json()
    assert len(remaining) == 1 and remaining[0]["id"] == c2
    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[keep]["course_id"] == c2


def test_deleting_video_leaves_course_intact(client):
    """The reverse direction: removing a video must not touch its course."""
    tid = _mk_teacher(client)
    cid = _mk_course(client, tid)
    vid = _seed_video("a.mp4", course_id=cid)

    assert client.delete(f"/api/corpus/video/{vid}").status_code == 200
    courses = client.get("/api/corpus/courses").json()
    assert len(courses) == 1
    assert courses[0]["video_count"] == 0


# ---------------------------------------------------------------------------
# Upload attribution
# ---------------------------------------------------------------------------

def test_upload_accepts_course_id(client, tmp_path):
    tid = _mk_teacher(client, "长谷川")
    cid = _mk_course(client, tid, "机器学习")

    mp4 = tmp_path / "lecture.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    with mp4.open("rb") as fh:
        resp = client.post(
            "/api/corpus/upload",
            files={"file": ("lecture.mp4", fh, "video/mp4")},
            data={"course_id": str(cid)},
        )
    assert resp.status_code == 202
    vid = resp.json()["video_id"]

    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[vid]["course_id"] == cid
    assert by_id[vid]["teacher_name"] == "长谷川"


def test_upload_without_course_id_is_unassigned(client, tmp_path):
    mp4 = tmp_path / "lecture.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    with mp4.open("rb") as fh:
        resp = client.post("/api/corpus/upload",
                           files={"file": ("lecture.mp4", fh, "video/mp4")})
    assert resp.status_code == 202
    vid = resp.json()["video_id"]
    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[vid]["course_id"] is None


def test_upload_with_unknown_course_falls_back_to_unassigned(client, tmp_path):
    """An unknown course must not lose the uploaded file — degrade to unassigned."""
    mp4 = tmp_path / "lecture.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    with mp4.open("rb") as fh:
        resp = client.post("/api/corpus/upload",
                           files={"file": ("lecture.mp4", fh, "video/mp4")},
                           data={"course_id": "9999"})
    assert resp.status_code == 202
    vid = resp.json()["video_id"]
    by_id = {v["id"]: v for v in client.get("/api/corpus/videos").json()}
    assert by_id[vid]["course_id"] is None


# ---------------------------------------------------------------------------
# db-viewer integration
# ---------------------------------------------------------------------------

def test_new_tables_readable_via_db_table_endpoint(client):
    tid = _mk_teacher(client, "长谷川")
    _mk_course(client, tid, "机器学习")

    for table in ("teachers", "courses"):
        resp = client.get(f"/api/corpus/db-table/{table}")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 1
        assert "name" in body["columns"]
