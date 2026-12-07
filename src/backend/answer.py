"""第 6 步：汇总结论。检索片段 → 答案 + 引用。

两种模式：
- llm：把 top-k 片段交给模型，要求只依据片段作答、句末标注出处
- extractive：没有 Key 或调用失败时的兜底，直接给出最相关的一段原文
两种模式的返回结构完全一致，C 不用区分。

出处标签分两种来源：
- 课件（slide）：第3章第18页
- 语音笔记（audio）：第3讲 12:35（按块起始时间戳）
"""

from backend.llm import chat

MAX_SNIPPET = 220
REJECT_TEXT = "课件里没有找到相关内容，换个问法或换一份课件试试。"
LOW_CONFIDENCE_TEXT = (
    "课件里没有找到明确的依据。下面列出的只是可能相关的页面，"
    "可以先核对，也可以换个问法再问一次。"
)

SYSTEM_PROMPT = (
    "你是课程答疑助手。只能依据给定的课件片段回答，不要编造片段以外的内容。"
    "答案控制在 120 字以内，结论后标注出处，格式如（第3章第18页）或（第3讲 12:35）。"
    "如果片段不足以回答，就直说课件里没有。"
)


def _mmss(start_ms: int) -> str:
    total = max(int(start_ms), 0) // 1000
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def reference(hit: dict, meta: dict | None) -> str:
    """一处引用的展示文本：课件到页，录音到时间戳。"""
    m = (meta or {}).get(hit["chunk_id"]) or {}
    course = m.get("course") or hit["course"]
    if m.get("source_type") == "audio" and m.get("start_ms") is not None:
        return f"{course} {_mmss(m['start_ms'])}"
    return f"{course}第{hit['slide_no']}页"


def _citations(hits: list[dict], meta: dict | None) -> list[dict]:
    items = []
    for h in hits:
        m = (meta or {}).get(h["chunk_id"]) or {}
        items.append(
            {
                "chunk_id": h["chunk_id"],
                "course": h["course"],
                "slide_no": h["slide_no"],
                "source_type": m.get("source_type", "slide"),
                "start_ms": m.get("start_ms"),
                "label": reference(h, meta),
                "text": h["text"][:MAX_SNIPPET],
                "score": round(h["score"], 4),
            }
        )
    return items


def _context(hits: list[dict], meta: dict | None) -> str:
    return "\n\n".join(f"【{reference(h, meta)}】{h['text'][:400]}" for h in hits)


def build_answer(question: str, hits: list[dict], meta: dict | None = None) -> dict:
    """meta: {chunk_id: {source_type, start_ms, ...}}，用来区分课件页与录音时间戳。"""
    if not hits:
        return {"answer": REJECT_TEXT, "citations": [], "source": "reject"}

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"课件片段：\n{_context(hits, meta)}\n\n问题：{question}"},
    ]
    text = chat(messages)
    if text:
        return {"answer": text, "citations": _citations(hits, meta), "source": "llm"}

    # 兜底：直接回最相关的一段，并注明出处
    top = hits[0]
    fallback = f"课件里的相关段落：{top['text'][:MAX_SNIPPET]}（{reference(top, meta)}）"
    return {"answer": fallback, "citations": _citations(hits, meta), "source": "extractive"}


def build_low_confidence(hits: list[dict], meta: dict | None = None,
                         reason: str = "") -> dict:
    """低置信：不硬答，说清"没找到明确依据"，同时把候选页交给用户自己判断。"""
    text = LOW_CONFIDENCE_TEXT + (f"（判定依据：{reason}）" if reason else "")
    return {"answer": text, "citations": _citations(hits, meta), "source": "low_confidence"}
