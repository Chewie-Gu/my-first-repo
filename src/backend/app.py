"""后端接口：/upload 与 /tutor（真接口，不是假数据）。

启动（在仓库根目录）：
    python src/backend/app.py
    # 默认 http://127.0.0.1:8000

两个接口：
    POST /upload   multipart，字段名 file，收 .pptx / .pdf / .json → 解析入库
    POST /tutor    JSON {"question": "...", "session_id": "可选"} → 答案 + 引用页码/时间戳

C 的前端直接调这两个；返回结构见 docs/字段清单.md 第三节。
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from flask import Flask, jsonify, request  # noqa: E402

from backend import config, db, index, turn_log  # noqa: E402
from backend.answer import build_answer  # noqa: E402
from retrieval.search import SCORERS, search  # noqa: E402

app = Flask(__name__)
app.json.ensure_ascii = False


@app.after_request
def add_cors(resp):
    """C 的页面可能从 file:// 或另一个端口打开，联调期先放开跨域。"""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


def _conn():
    return db.init_db()


@app.get("/")
@app.get("/health")
def health():
    conn = _conn()
    s = index.stats(conn)
    conn.close()
    return jsonify(
        {
            "ok": True,
            "schema": db.SCHEMA_VERSION,
            "db": str(config.db_path()),
            "llm_ready": config.llm_ready(),
            "scorers": list(SCORERS),
            "counts": s,
        }
    )


@app.post("/upload")
def upload():
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"ok": False, "error": "缺少文件，字段名应为 file"}), 400
    name = Path(f.filename).name
    if Path(name).suffix.lower() not in index.SUPPORTED_SUFFIXES:
        return jsonify({"ok": False, "error": "只支持 .pptx / .pdf / .json（.json 为语音笔记转写文件）"}), 400

    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved = config.UPLOAD_DIR / name
    f.save(saved)

    conn = _conn()
    try:
        info = index.index_file(conn, saved)
    except Exception as exc:  # 解析失败要把原因告诉调用方，而不是吞掉
        conn.close()
        return jsonify({"ok": False, "error": f"解析失败：{exc}"}), 400
    s = index.stats(conn)
    conn.close()
    payload = {"ok": True, **info, "total_chunks": s["chunks"]}
    if info["replaced"]:
        payload["message"] = (
            f"已覆盖同名课程的旧索引：{'、'.join(info['replaced'])}"
            "（同一课程名下只保留一份索引）"
        )
    return jsonify(payload)


@app.post("/tutor")
def tutor():
    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or "").strip()
    if not question:
        return jsonify({"ok": False, "error": "缺少 question"}), 400

    scorer = payload.get("scorer") or config.DEFAULT_SCORER
    if scorer not in SCORERS:
        return jsonify({"ok": False, "error": f"未知 scorer：{scorer}", "可选": list(SCORERS)}), 400
    top_k = min(max(int(payload.get("top_k") or config.TOP_K), 1), 10)

    started = time.perf_counter()
    conn = _conn()
    hits = search(conn, question, top_k=top_k, scorer=scorer)
    meta = index.chunk_meta(conn, [h["chunk_id"] for h in hits])
    result = build_answer(question, hits, meta)
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    session_id = turn_log.ensure_session(conn, payload.get("session_id"))
    round_no = turn_log.next_round(conn, session_id)
    top_chunk = hits[0]["chunk_id"] if hits else None
    turn_log.log_turn(
        conn,
        session_id=session_id,
        round_no=round_no,
        question=question,
        user_answer=payload.get("user_answer"),
        chunk_id=top_chunk,
        elapsed_ms=elapsed_ms,
    )
    conn.close()

    return jsonify(
        {
            "ok": True,
            "session_id": session_id,
            "round_no": round_no,
            "answer": result["answer"],
            "source": result["source"],
            "scorer": scorer,
            "elapsed_ms": elapsed_ms,
            "citations": result["citations"],
        }
    )


@app.get("/session/<session_id>")
def session_detail(session_id: str):
    conn = _conn()
    turns = turn_log.list_turns(conn, session_id)
    conn.close()
    return jsonify({"ok": True, "session_id": session_id, "turns": turns})


if __name__ == "__main__":
    db.init_db().close()
    print(f"后端启动：http://127.0.0.1:8000   数据库：{config.db_path()}")
    print(f"LLM 已配置：{config.llm_ready()}   默认 scorer：{config.DEFAULT_SCORER}")
    app.run(host="127.0.0.1", port=8000, debug=False)
