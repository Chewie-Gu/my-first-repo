"""建库与连接：五张业务表 + 一张 FTS5 虚表。

schema 版本：v1.2（v1.1 基础上给 session / turn 加多轮追问字段，只加不改）。
字段含义见 docs/字段清单.md，切块规则见 docs/切块方案.md。
"""

import sqlite3
from pathlib import Path

from backend.config import db_path

SCHEMA_VERSION = "v1.2"

SCHEMA_SQL = """
-- 1. 课程
CREATE TABLE IF NOT EXISTS course (
    course_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL
);

-- 2. 课件（一次上传一行，便于溯源与替换）
CREATE TABLE IF NOT EXISTS courseware (
    courseware_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id     INTEGER NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
    filename      TEXT NOT NULL,
    page_count    INTEGER NOT NULL,
    chunk_count   INTEGER NOT NULL,
    uploaded_at   TEXT NOT NULL
);

-- 3. 文本块（一页一块；语音笔记按合并后的段落一块）
CREATE TABLE IF NOT EXISTS chunk (
    chunk_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    courseware_id INTEGER NOT NULL REFERENCES courseware(courseware_id) ON DELETE CASCADE,
    course        TEXT NOT NULL,
    slide_no      INTEGER NOT NULL,
    title         TEXT,
    raw_text      TEXT NOT NULL,
    tokenized     TEXT NOT NULL,
    source_type   TEXT NOT NULL DEFAULT 'slide',
    start_ms      INTEGER
);

-- 4. 会话（一次提问进入一个会话，多轮追问共用）
CREATE TABLE IF NOT EXISTS session (
    session_id    TEXT PRIMARY KEY,
    courseware_id INTEGER REFERENCES courseware(courseware_id) ON DELETE SET NULL,
    status        TEXT NOT NULL DEFAULT 'active',
    original_question TEXT,
    level         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- 5. 追问轮次（没有它就算不出先答率 / 平均轮次 / 放弃率）
CREATE TABLE IF NOT EXISTS turn (
    turn_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL REFERENCES session(session_id) ON DELETE CASCADE,
    round_no    INTEGER NOT NULL,
    chunk_id    INTEGER,
    question    TEXT NOT NULL,
    user_answer TEXT,
    diagnosis   TEXT,
    level       TEXT,
    top_score   REAL,
    coverage    REAL,
    elapsed_ms  INTEGER,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunk_course   ON chunk(course, slide_no);
CREATE INDEX IF NOT EXISTS idx_turn_session   ON turn(session_id, round_no);

-- 6. FTS5 虚表：body 存 jieba 切词结果，raw 存原文用于回显
--    字段必须与 retrieval/search.py 的 init_index 保持一致
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    course,
    slide_no UNINDEXED,
    body,
    raw      UNINDEXED
);
"""

BUSINESS_TABLES = ["course", "courseware", "chunk", "session", "turn"]


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """打开连接；传 :memory: 用于测试。父目录不存在时自动创建。"""
    if path is None:
        path = db_path()
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")   # 备份/并发写时等 5 秒而不是直接报 locked
    return conn


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """老库升级：只加列不删改。v1 → v1.1 补 chunk 两列；v1.2 补 session / turn 追问字段。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(chunk)")}
    if "source_type" not in cols:
        conn.execute("ALTER TABLE chunk ADD COLUMN source_type TEXT NOT NULL DEFAULT 'slide'")
    if "start_ms" not in cols:
        conn.execute("ALTER TABLE chunk ADD COLUMN start_ms INTEGER")

    session_cols = {r["name"] for r in conn.execute("PRAGMA table_info(session)")}
    if "original_question" not in session_cols:
        conn.execute("ALTER TABLE session ADD COLUMN original_question TEXT")
    if "level" not in session_cols:
        conn.execute("ALTER TABLE session ADD COLUMN level TEXT")

    turn_cols = {r["name"] for r in conn.execute("PRAGMA table_info(turn)")}
    if "level" not in turn_cols:
        conn.execute("ALTER TABLE turn ADD COLUMN level TEXT")
    if "top_score" not in turn_cols:
        conn.execute("ALTER TABLE turn ADD COLUMN top_score REAL")
    if "coverage" not in turn_cols:
        conn.execute("ALTER TABLE turn ADD COLUMN coverage REAL")


def init_db(path: str | Path | None = None) -> sqlite3.Connection:
    """建表（幂等），返回已建好 schema 的连接。"""
    conn = connect(path)
    conn.executescript(SCHEMA_SQL)
    _ensure_columns(conn)
    conn.commit()
    return conn


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r["name"] for r in rows]


if __name__ == "__main__":
    c = init_db()
    print("数据库：", db_path())
    print("schema：", SCHEMA_VERSION)
    print("表：", ", ".join(table_names(c)))
