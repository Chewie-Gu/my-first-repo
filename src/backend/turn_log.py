"""第 7 步：会话与轮次落库。

W2 只要求"落得下来"：轮次序号、问题、用户作答、耗时。
W3 接追问后，A 会往 diagnosis 里写「命中 / 部分 / 偏离 / 未答」，
指标（先答率、平均轮次、放弃率）都从这张表算。
"""

import sqlite3
import uuid
from datetime import datetime


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ensure_session(conn: sqlite3.Connection, session_id: str | None = None,
                   courseware_id: int | None = None) -> str:
    """没有会话就建一个；有就刷新 updated_at。返回 session_id。"""
    if not session_id:
        session_id = uuid.uuid4().hex[:12]
    row = conn.execute(
        "SELECT session_id FROM session WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE session SET updated_at = ? WHERE session_id = ?", (_now(), session_id)
        )
    else:
        conn.execute(
            "INSERT INTO session (session_id, courseware_id, status, created_at, updated_at)"
            " VALUES (?, ?, 'active', ?, ?)",
            (session_id, courseware_id, _now(), _now()),
        )
    conn.commit()
    return session_id


def next_round(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(round_no), 0) AS n FROM turn WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row["n"] + 1


def log_turn(conn: sqlite3.Connection, session_id: str, round_no: int, question: str,
             user_answer: str | None = None, chunk_id: int | None = None,
             diagnosis: str | None = None, elapsed_ms: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO turn (session_id, round_no, chunk_id, question, user_answer,"
        " diagnosis, elapsed_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, round_no, chunk_id, question, user_answer, diagnosis, elapsed_ms, _now()),
    )
    conn.commit()
    return cur.lastrowid


def list_turns(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT turn_id, round_no, chunk_id, question, user_answer, diagnosis,"
        " elapsed_ms, created_at FROM turn WHERE session_id = ? ORDER BY round_no",
        (session_id,),
    ).fetchall()
    return [dict(r) for r in rows]
