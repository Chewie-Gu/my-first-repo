"""第 7 步：会话与轮次落库。

W2 只要求"落得下来"：轮次序号、问题、用户作答、耗时。
W3 起 session 带原始问题与当前追问层级（L1/L2/L3），turn 带诊断标签、层级、top1 分数与覆盖率；
指标（先答率、平均轮次、放弃率）都从这两张表算。
"""

import sqlite3
import uuid
from datetime import datetime


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ensure_session(conn: sqlite3.Connection, session_id: str | None = None,
                   courseware_id: int | None = None,
                   original_question: str | None = None,
                   level: str | None = None) -> str:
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
            "INSERT INTO session (session_id, courseware_id, status, original_question, level,"
            " created_at, updated_at) VALUES (?, ?, 'active', ?, ?, ?, ?)",
            (session_id, courseware_id, original_question, level, _now(), _now()),
        )
    conn.commit()
    return session_id


def get_session(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM session WHERE session_id = ?", (session_id,)).fetchone()
    return dict(row) if row else None


def set_session(conn: sqlite3.Connection, session_id: str, *, status: str | None = None,
                level: str | None = None) -> None:
    """更新会话状态或当前层级（status: active / done / dropped）。"""
    fields, values = ["updated_at = ?"], [_now()]
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if level is not None:
        fields.append("level = ?")
        values.append(level)
    values.append(session_id)
    conn.execute(f"UPDATE session SET {', '.join(fields)} WHERE session_id = ?", values)
    conn.commit()


def next_round(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(round_no), 0) AS n FROM turn WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row["n"] + 1


def log_turn(conn: sqlite3.Connection, session_id: str, round_no: int, question: str,
             user_answer: str | None = None, chunk_id: int | None = None,
             diagnosis: str | None = None, elapsed_ms: int | None = None,
             level: str | None = None, top_score: float | None = None,
             coverage: float | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO turn (session_id, round_no, chunk_id, question, user_answer,"
        " diagnosis, level, top_score, coverage, elapsed_ms, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, round_no, chunk_id, question, user_answer, diagnosis, level,
         top_score, coverage, elapsed_ms, _now()),
    )
    conn.commit()
    return cur.lastrowid


def last_turn(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM turn WHERE session_id = ? ORDER BY round_no DESC LIMIT 1", (session_id,)
    ).fetchone()
    return dict(row) if row else None


def answer_turn(conn: sqlite3.Connection, turn_id: int, user_answer: str,
                diagnosis: str, elapsed_ms: int | None = None) -> None:
    """把学生对某一轮追问的作答与诊断结论写回该轮。"""
    conn.execute(
        "UPDATE turn SET user_answer = ?, diagnosis = ?, elapsed_ms = ? WHERE turn_id = ?",
        (user_answer, diagnosis, elapsed_ms, turn_id),
    )
    conn.commit()


def list_turns(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT turn_id, round_no, chunk_id, question, user_answer, diagnosis, level,"
        " top_score, coverage, elapsed_ms, created_at FROM turn"
        " WHERE session_id = ? ORDER BY round_no",
        (session_id,),
    ).fetchall()
    return [dict(r) for r in rows]
