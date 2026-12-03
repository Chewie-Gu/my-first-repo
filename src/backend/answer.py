"""第 6 步：汇总结论。检索片段 → 答案 + 引用。

两种模式：
- llm：把 top-k 片段交给模型，要求只依据片段作答、句末标注（第X章第Y页）
- extractive：没有 Key 或调用失败时的兜底，直接给出最相关的一页原文
两种模式的返回结构完全一致，C 不用区分。
"""

from backend.llm import chat

MAX_SNIPPET = 220
REJECT_TEXT = "课件里没有找到相关内容，换个问法或换一份课件试试。"

SYSTEM_PROMPT = (
    "你是课程答疑助手。只能依据给定的课件片段回答，不要编造片段以外的内容。"
    "答案控制在 120 字以内，结论后标注出处，格式如（第3章第18页）。"
    "如果片段不足以回答，就直说课件里没有。"
)


def _citations(hits: list[dict]) -> list[dict]:
    return [
        {
            "chunk_id": h["chunk_id"],
            "course": h["course"],
            "slide_no": h["slide_no"],
            "text": h["text"][:MAX_SNIPPET],
            "score": round(h["score"], 4),
        }
        for h in hits
    ]


def _context(hits: list[dict]) -> str:
    lines = []
    for h in hits:
        lines.append(f"【{h['course']}第{h['slide_no']}页】{h['text'][:400]}")
    return "\n\n".join(lines)


def build_answer(question: str, hits: list[dict]) -> dict:
    if not hits:
        return {"answer": REJECT_TEXT, "citations": [], "source": "reject"}

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"课件片段：\n{_context(hits)}\n\n问题：{question}"},
    ]
    text = chat(messages)
    if text:
        return {"answer": text, "citations": _citations(hits), "source": "llm"}

    # 兜底：直接回最相关的一段，并注明出处
    top = hits[0]
    fallback = f"课件里的相关段落：{top['text'][:MAX_SNIPPET]}（{top['course']}第{top['slide_no']}页）"
    return {"answer": fallback, "citations": _citations(hits), "source": "extractive"}
