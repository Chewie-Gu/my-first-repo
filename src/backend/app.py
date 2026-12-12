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

from backend import config, db, importer, index, turn_log  # noqa: E402
from backend.answer import (  # noqa: E402
    REJECT_TEXT, build_answer, build_final_answer, build_low_confidence,
)
from retrieval import diagnose, followup, relevance  # noqa: E402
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
    mode = payload.get("mode") or "direct"
    if mode not in ("direct", "socratic"):
        return jsonify({"ok": False, "error": f"未知 mode：{mode}，可选 direct / socratic"}), 400
    if mode == "socratic":
        return _socratic(payload)
    if not question:
        return jsonify({"ok": False, "error": "缺少 question"}), 400

    scorer = payload.get("scorer") or config.DEFAULT_SCORER
    if scorer not in SCORERS:
        return jsonify({"ok": False, "error": f"未知 scorer：{scorer}", "可选": list(SCORERS)}), 400
    top_k = min(max(int(payload.get("top_k") or config.TOP_K), 1), 10)

    started = time.perf_counter()
    conn = _conn()
    try:
        hits = search(conn, question, top_k=top_k, scorer=scorer)
        meta = index.chunk_meta(conn, [h["chunk_id"] for h in hits])
        verdict = relevance.assess(conn, question, hits)
        if verdict["low"]:
            result = (build_low_confidence(hits, meta, verdict["reason"]) if hits
                      else {"answer": REJECT_TEXT, "citations": [], "source": "reject"})
        else:
            result = build_answer(question, hits, meta)
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        session_id = turn_log.ensure_session(conn, payload.get("session_id"),
                                             original_question=question)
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
            top_score=hits[0]["score"] if hits else None,
            coverage=verdict["coverage"],
        )
    except Exception as exc:  # 兜底：不让异常直接把 Flask 500 页面丢给前端
        conn.close()
        return jsonify({"ok": False, "error": f"服务异常：{exc}"}), 500
    conn.close()

    return jsonify(
        {
            "ok": True,
            "mode": "direct",
            "session_id": session_id,
            "round_no": round_no,
            "answer": result["answer"],
            "source": result["source"],
            "scorer": scorer,
            "elapsed_ms": elapsed_ms,
            "low_confidence": verdict["low"],
            "citations": result["citations"],
        }
    )


# ── W3：苏格拉底式多轮（先反问 → 学生作答 → 诊断 → 再追问，3 轮封顶给结论） ──

MAX_SOCRATIC_ROUNDS = followup.MAX_ROUNDS


def _chunk_text(conn, chunk_id) -> str:
    if chunk_id is None:
        return ""
    row = conn.execute("SELECT raw_text FROM chunk WHERE chunk_id = ?", (chunk_id,)).fetchone()
    return row["raw_text"] if row else ""


def _final_answer(conn, question: str, scorer: str, top_k: int,
                   dialogue: list[dict] | None = None,
                   diagnosis=None) -> tuple[dict, dict]:
    """收敛时重新检索一次原问题，带着追问记录生成最终解答（不是罗列原文）。"""
    # 收尾多取几页：最终答案要覆盖「区别 / 使用场景」，3 页经常不够
    final_top_k = min(max(top_k, 5), 10)
    hits = search(conn, question, top_k=final_top_k, scorer=scorer)
    meta = index.chunk_meta(conn, [h["chunk_id"] for h in hits])
    result = (build_final_answer(question, hits, meta, dialogue, diagnosis) if hits
              else {"answer": REJECT_TEXT, "citations": [], "source": "reject"})
    return result, {"hits": hits, "meta": meta}


def _socratic(payload: dict):
    """mode=socratic 的完整状态机；返回结构里始终保留 answer / citations，前端可渐进接入。"""
    question = (payload.get("question") or "").strip()
    session_id = (payload.get("session_id") or "").strip()
    user_answer = payload.get("user_answer")
    action = payload.get("action")
    scorer = payload.get("scorer") or config.DEFAULT_SCORER
    if scorer not in SCORERS:
        return jsonify({"ok": False, "error": f"未知 scorer：{scorer}"}), 400
    top_k = min(max(int(payload.get("top_k") or config.TOP_K), 1), 10)

    conn = _conn()
    try:
        # ── 已有会话：继续作答 / 放弃 ────────────────────────────
        if session_id:
            sess = turn_log.get_session(conn, session_id)
            if sess is None:
                conn.close()
                return jsonify({"ok": False, "error": "会话不存在"}), 404
            if sess["status"] != "active":
                conn.close()
                return jsonify({"ok": False, "error": f"会话已结束（{sess['status']}）"}), 409
            last = turn_log.last_turn(conn, session_id)
            if last is None:
                conn.close()
                return jsonify({"ok": False, "error": "会话里没有轮次记录"}), 409

            original = sess["original_question"] or last["question"]
            round_no = last["round_no"]

            if action == "give_up":
                turn_log.set_session(conn, session_id, status="dropped")
                result, _ = _final_answer(
                    conn, original, scorer, top_k,
                    turn_log.list_turns(conn, session_id), last["diagnosis"],
                )
                conn.close()
                return jsonify({"ok": True, "mode": "socratic", "action": "conclude",
                                "session_id": session_id, "round_no": round_no,
                                "status": "dropped", "diagnosis": last["diagnosis"],
                                **result})

            if user_answer is None or not str(user_answer).strip():
                conn.close()
                return jsonify({"ok": False, "error": "继续追问需要 user_answer"}), 400

            group = followup.match_group(original)
            diag = diagnose.diagnose(
                last["question"], str(user_answer),
                (group or {}).get("key_points"), _chunk_text(conn, last["chunk_id"]),
            )
            turn_log.answer_turn(conn, last["turn_id"], str(user_answer), diag["label"],
                                 payload.get("elapsed_ms"))

            # 答对不等于结束：命中就再深一层（L1→L2→L3），第 3 轮才收敛给结论
            if round_no >= MAX_SOCRATIC_ROUNDS:
                turn_log.set_session(conn, session_id, status="done")
                result, _ = _final_answer(
                    conn, original, scorer, top_k,
                    turn_log.list_turns(conn, session_id), diag,
                )
                conn.close()
                return jsonify({"ok": True, "mode": "socratic", "action": "conclude",
                                "session_id": session_id, "round_no": round_no,
                                "status": "done", "diagnosis": diag, **result})

            nxt = followup.next_prompt(original, round_no + 1, diag)
            if nxt is None:
                turn_log.set_session(conn, session_id, status="done")
                result, _ = _final_answer(
                    conn, original, scorer, top_k,
                    turn_log.list_turns(conn, session_id), diag,
                )
                conn.close()
                return jsonify({"ok": True, "mode": "socratic", "action": "conclude",
                                "session_id": session_id, "round_no": round_no,
                                "status": "done", "diagnosis": diag, **result})

            turn_log.set_session(conn, session_id, level=nxt["level"])
            turn_log.log_turn(
                conn, session_id=session_id, round_no=round_no + 1,
                question=nxt["prompt"], chunk_id=last["chunk_id"],
                level=nxt["level"], top_score=last["top_score"], coverage=last["coverage"],
            )
            conn.close()
            return jsonify({"ok": True, "mode": "socratic", "action": "ask",
                            "session_id": session_id, "round_no": round_no + 1,
                            "level": nxt["level"], "prompt": nxt["prompt"],
                            "prompt_source": nxt["source"], "answer": nxt["prompt"],
                            "citations": [], "source": "socratic", "diagnosis": diag})

        # ── 新会话：检索 → 决定拒答还是问第一层 ──────────────────
        if not question:
            conn.close()
            return jsonify({"ok": False, "error": "缺少 question"}), 400

        hits = search(conn, question, top_k=top_k, scorer=scorer)
        meta = index.chunk_meta(conn, [h["chunk_id"] for h in hits])
        verdict = relevance.assess(conn, question, hits)
        sid = turn_log.ensure_session(conn, None, original_question=question)

        if verdict["low"]:
            result = (build_low_confidence(hits, meta, verdict["reason"]) if hits
                      else {"answer": REJECT_TEXT, "citations": [], "source": "reject"})
            turn_log.set_session(conn, sid, status="done")
            turn_log.log_turn(
                conn, session_id=sid, round_no=1, question=question,
                chunk_id=hits[0]["chunk_id"] if hits else None,
                top_score=hits[0]["score"] if hits else None,
                coverage=verdict["coverage"],
            )
            conn.close()
            return jsonify({"ok": True, "mode": "socratic", "action": "reject",
                            "session_id": sid, "round_no": 1, "status": "done",
                            "verdict": verdict, **result})

        prompt = followup.next_prompt(question, 1)
        turn_log.set_session(conn, sid, level=prompt["level"])
        turn_log.log_turn(
            conn, session_id=sid, round_no=1, question=prompt["prompt"],
            chunk_id=hits[0]["chunk_id"], level=prompt["level"],
            top_score=hits[0]["score"], coverage=verdict["coverage"],
        )
        conn.close()
        return jsonify({"ok": True, "mode": "socratic", "action": "ask",
                        "session_id": sid, "round_no": 1, "level": prompt["level"],
                        "prompt": prompt["prompt"], "prompt_source": prompt["source"],
                        "answer": prompt["prompt"], "citations": [], "source": "socratic"})
    except Exception as exc:
        conn.close()
        return jsonify({"ok": False, "error": f"服务异常：{exc}"}), 500


@app.get("/session/<session_id>")
def session_detail(session_id: str):
    conn = _conn()
    turns = turn_log.list_turns(conn, session_id)
    conn.close()
    return jsonify({"ok": True, "session_id": session_id, "turns": turns})


# ── 外部协作接口：给语音笔记组用，与前端接口隔离，不写 turn 表（不污染评测数据） ──

def _external_denied():
    """配了 token 就必须带 X-API-Token；没配 token 只允许本机调用。"""
    if config.EXTERNAL_API_TOKEN:
        if request.headers.get("X-API-Token") != config.EXTERNAL_API_TOKEN:
            return jsonify({"ok": False, "error": "X-API-Token 缺失或不正确"}), 401
        return None
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({
            "ok": False,
            "error": "服务端未配置 EXTERNAL_API_TOKEN，目前只允许本机调用",
        }), 403
    return None


@app.post("/external/import")
def external_import():
    """接收一讲转写（契约 segments 或 timestamps 均可），入库供检索与追问。"""
    denied = _external_denied()
    if denied:
        return denied
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    if len(request.get_data()) > 5 * 1024 * 1024:
        return jsonify({"ok": False, "error": "单讲转写不超过 5MB"}), 413

    try:
        pages = importer.parse_voice_note_data(data)
    except importer.VoiceNoteError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    conn = _conn()
    try:
        info = index.index_pages(conn, pages, f"{data.get('lecture_id') or 'voice'}.json")
    except Exception as exc:
        conn.close()
        return jsonify({"ok": False, "error": f"入库失败：{exc}"}), 400
    conn.close()

    payload = {"ok": True, **info}
    if info["replaced"]:
        payload["message"] = f"已覆盖同名讲次：{'、'.join(info['replaced'])}"
    return jsonify(payload)


@app.post("/external/ask")
def external_ask():
    """给外部系统一次一问一答，返回带页码/时间戳的引用；不落 turn 表。"""
    denied = _external_denied()
    if denied:
        return denied
    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or "").strip()
    if not question:
        return jsonify({"ok": False, "error": "缺少 question"}), 400
    top_k = min(max(int(payload.get("top_k") or config.TOP_K), 1), 10)

    conn = _conn()
    try:
        hits = search(conn, question, top_k=top_k, scorer=config.DEFAULT_SCORER)
        if not hits:
            result = {"answer": REJECT_TEXT, "citations": [], "source": "reject"}
        else:
            meta = index.chunk_meta(conn, [h["chunk_id"] for h in hits])
            verdict = relevance.assess(conn, question, hits)
            if verdict["low"]:
                result = build_low_confidence(hits, meta, verdict["reason"])
            else:
                result = build_answer(question, hits, meta)
    except Exception as exc:
        conn.close()
        return jsonify({"ok": False, "error": f"服务异常：{exc}"}), 500
    conn.close()
    return jsonify({"ok": True, **result})


if __name__ == "__main__":
    db.init_db().close()
    print(f"后端启动：http://127.0.0.1:8000   数据库：{config.db_path()}")
    print(f"LLM 已配置：{config.llm_ready()}   默认 scorer：{config.DEFAULT_SCORER}")
    app.run(host="127.0.0.1", port=8000, debug=False)
