"""第 2 步：建索引。课件（pptx / pdf）与语音笔记（json）→ chunk 表 + chunks_fts 虚表。

分词只走 retrieval.search.tokenize 一处实现，避免入库和检索用两套切法。
同一门课重复上传时先清空旧数据，保证"库里只有一份该课索引"。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from backend.importer import parse_voice_note
from backend.parser import parse_any
from retrieval.search import add_chunks, tokenize

SUPPORTED_SUFFIXES = {".pptx", ".pdf", ".json"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def reset_course(conn: sqlite3.Connection, course: str) -> None:
    """清空某门课的全部索引（FTS 虚表 + chunk + courseware + course 本身）。"""
    conn.execute("DELETE FROM chunks_fts WHERE course = ?", (course,))
    conn.execute("DELETE FROM chunk WHERE course = ?", (course,))
    rows = conn.execute(
        "SELECT course_id FROM course WHERE name = ?", (course,)
    ).fetchall()
    for r in rows:
        conn.execute("DELETE FROM courseware WHERE course_id = ?", (r["course_id"],))
        conn.execute("DELETE FROM course WHERE course_id = ?", (r["course_id"],))
    conn.commit()


def _existing_filenames(conn: sqlite3.Connection, course: str) -> list[str]:
    """该 course 名下已入库的课件文件名，用于告知调用方"哪些被覆盖了"。"""
    rows = conn.execute(
        "SELECT cw.filename FROM courseware cw"
        " JOIN course c ON c.course_id = cw.course_id"
        " WHERE c.name = ?",
        (course,),
    ).fetchall()
    return [r["filename"] for r in rows]


def index_file(conn: sqlite3.Connection, path: str | Path) -> dict:
    """解析并入库一份课件（.pptx / .pdf）或语音笔记（.json），返回入库统计。

    同一 course 名重复上传时按"后到覆盖先到"处理（同名不同格式也覆盖），
    返回里的 replaced 列出被替换掉的原文件名，供前端提示。
    """
    path = Path(path)
    pages = parse_voice_note(path) if path.suffix.lower() == ".json" else parse_any(path)
    return index_pages(conn, pages, path.name)


def index_pages(conn: sqlite3.Connection, pages: list[dict], filename: str) -> dict:
    """把页列表入库并返回统计；文件上传与外部接口共用这一处，保证口径一致。"""
    if not pages:
        raise ValueError(
            f"{filename} 没有可入库的文本页"
            "（扫描件/纯图片 PDF 没有文本层，需要先做 OCR；课件请用可复制文字的导出格式）"
        )

    course = pages[0]["course"]
    replaced = _existing_filenames(conn, course)
    reset_course(conn, course)

    cur = conn.execute(
        "INSERT INTO course (name, created_at) VALUES (?, ?)", (course, _now())
    )
    course_id = cur.lastrowid

    cur = conn.execute(
        "INSERT INTO courseware (course_id, filename, page_count, chunk_count, uploaded_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (course_id, filename, len(pages), len(pages), _now()),
    )
    courseware_id = cur.lastrowid

    fts_rows = []
    for p in pages:
        cur = conn.execute(
            "INSERT INTO chunk"
            " (courseware_id, course, slide_no, title, raw_text, tokenized, source_type, start_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                courseware_id,
                course,
                p["slide_no"],
                p["title"],
                p["text"],
                tokenize(p["text"]),
                p.get("source_type", "slide"),
                p.get("start_ms"),
            ),
        )
        fts_rows.append((cur.lastrowid, course, p["slide_no"], p["text"]))

    # 分词与写入 FTS 由 A 的接口负责，这里只给原始文本
    add_chunks(conn, fts_rows)
    conn.commit()

    return {
        "course": course,
        "filename": filename,
        "pages": len(pages),
        "chunks": len(fts_rows),
        "source_type": pages[0].get("source_type", "slide"),
        "courseware_id": courseware_id,
        "replaced": replaced,
    }


def chunk_meta(conn: sqlite3.Connection, chunk_ids: list[int]) -> dict[int, dict]:
    """按 chunk_id 取来源信息，供 /tutor 生成「第3讲 12:35」这类引用。"""
    if not chunk_ids:
        return {}
    marks = ",".join("?" * len(chunk_ids))
    rows = conn.execute(
        f"SELECT chunk_id, course, slide_no, source_type, start_ms FROM chunk WHERE chunk_id IN ({marks})",
        chunk_ids,
    ).fetchall()
    return {
        r["chunk_id"]: {
            "course": r["course"],
            "slide_no": r["slide_no"],
            "source_type": r["source_type"],
            "start_ms": r["start_ms"],
        }
        for r in rows
    }


def index_dir(conn: sqlite3.Connection, folder: str | Path) -> list[dict]:
    """把一个目录下的 .pptx / .pdf / .json 全部入库，按文件名排序。"""
    folder = Path(folder)
    files = sorted(p for suffix in SUPPORTED_SUFFIXES for p in folder.glob(f"*{suffix}"))
    return [index_file(conn, p) for p in files]


def stats(conn: sqlite3.Connection) -> dict:
    def count(table: str) -> int:
        return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]

    return {
        "courses": count("course"),
        "courseware": count("courseware"),
        "chunks": count("chunk"),
        "sessions": count("session"),
        "turns": count("turn"),
        "fts_rows": count("chunks_fts"),
    }
