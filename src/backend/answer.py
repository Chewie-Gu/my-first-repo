"""第 6 步：汇总结论。检索片段 → 答案 + 引用。

两种模式：
- llm：把 top-k 片段交给模型，要求只依据片段作答、句末标注出处
- extractive：没有 Key 或调用失败时的兜底，直接给出最相关的一段原文
两种模式的返回结构完全一致，C 不用区分。

出处标签分两种来源：
- 课件（slide）：第3章第18页
- 语音笔记（audio）：第3讲 12:35（按块起始时间戳）
"""

import re

from backend.llm import chat
from retrieval.search import query_terms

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


# ── W3 追问收尾：结合原始问题 + 追问记录 + 课件片段，给一份真正回答问题的最终答案 ──

FINAL_SYSTEM_PROMPT = (
    "你是课程答疑助手。学生已经和你进行了几轮追问，现在需要一份最终解答。"
    "要求：1）先用一两句话直接回答学生最初的问题；"
    "2）再分步解释知识点，只依据给定课件片段，不要编造；"
    "3）结合学生前几轮的回答，点出他卡在哪、补上缺的那一步；"
    "4）给一个课件里的例子或使用场景；"
    "5）最后用一句话总结。"
    "总长度 250–450 字；每个结论后标注出处，格式如（第3章第18页）或（第3讲 12:35）。"
    "如果片段不足以回答，明确说明缺什么，不要用无关内容凑字数。"
)

SENT_SPLIT = re.compile(r"[。！？；!?;]+")
BULLET = re.compile(r"^[\s•·\-–—*]+")
LINE_BREAK = re.compile(r"[\r\n]+")
CJK = re.compile(r"[\u4e00-\u9fff]")


def _join_lines(text: str) -> str:
    """PPT 折行：中文接中文直接连上，其余情况补一个逗号，避免把词切断。"""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    out = lines[0]
    for line in lines[1:]:
        if CJK.match(out[-1:]) and CJK.match(line[:1]):
            out += line
        else:
            out += "，" + line
    return out


def _sentences(text: str) -> list[str]:
    # 折行先合并，再去掉中文之间的排版空格
    normalized = _join_lines(text)
    normalized = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", normalized)
    normalized = re.sub(r"[ \t]{2,}", " ", normalized)
    parts = [BULLET.sub("", p).strip() for p in SENT_SPLIT.split(normalized)]
    cleaned = []
    for p in parts:
        p = p.lstrip("，,;； ")
        for prefix in ("备注：", "备注:", "说明：", "说明:"):
            if p.startswith(prefix):
                p = p[len(prefix):].strip()
        p = p.replace("备注：", "").replace("备注:", "").replace("说明：", "").replace("说明:", "")
        p = p.strip("，,;； ")
        if len(p) >= 6:
            cleaned.append(p)
    return cleaned


def _rank_sentences(text: str, terms: list[str], entities: list[str] | None = None
                    ) -> list[tuple[int, str]]:
    """按「命中实体词 2 分、命中其它实义词 1 分」排序；同分取更短（更像定义/结论）。"""
    entities = entities if entities is not None else [t for t in terms if t.isascii() and len(t) >= 2]
    ranked = []
    for sentence in _sentences(text):
        score = 2 * sum(1 for t in entities if t in sentence) + \
                sum(1 for t in terms if t not in entities and t in sentence)
        if score:
            ranked.append((score, sentence))
    ranked.sort(key=lambda x: (x[0], -len(x[1])), reverse=True)
    return ranked


def _best_sentence(text: str, terms: list[str]) -> str:
    ranked = _rank_sentences(text, terms)
    if ranked:
        return ranked[0][1]
    sents = _sentences(text)
    return sents[0] if sents else (text or "")[:120]


def _dialogue_text(dialogue: list[dict] | None) -> str:
    if not dialogue:
        return "（学生没有作答记录）"
    lines = []
    for d in dialogue:
        answer = (d.get("user_answer") or "").strip() or "（未作答）"
        lines.append(
            f"第{d.get('round_no')}轮 问：{d.get('question')} 答：{answer}"
            f" 诊断：{d.get('diagnosis') or '未诊断'}"
        )
    return "\n".join(lines)


def _diagnosis_label(diagnosis) -> str:
    if isinstance(diagnosis, dict):
        return diagnosis.get("label") or ""
    return diagnosis or ""


def _extractive_final(question: str, hits: list[dict], meta: dict | None,
                      dialogue: list[dict] | None, diagnosis) -> dict:
    """没配模型时的结构化兜底：结论句 + 分页依据 + 例子 + 卡点 + 小结，全部来自课件原文。

    结论句按「命中问题实义词的个数」全局排序，而不是按检索名次取前三页——
    这样「float 与 double 的区别」会优先选到同时包含两个词的那一页。
    """
    terms = query_terms(question)

    ranked: list[tuple[int, str, str]] = []   # (命中权重, 句子, 出处)
    for h in hits[:5]:
        for score, sentence in _rank_sentences(h["text"], terms)[:2]:
            ranked.append((score, sentence, reference(h, meta)))
    ranked.sort(key=lambda x: (x[0], -len(x[1])), reverse=True)

    picked: list[tuple[str, str]] = []
    for _, sentence, label in ranked:
        if all(sentence != p[0] for p in picked):
            picked.append((sentence, label))
        if len(picked) >= 2:
            break
    if not picked:  # 问题词一个都没命中时，退回第一页的首句，避免空答案
        picked.append((_best_sentence(hits[0]["text"], terms), reference(hits[0], meta)))

    conclusion = "；".join(f"{s}（{label}）" for s, label in picked)

    # 依据：每页再挑一句「结论之外」的原文；只命中 1 个泛词的页面（如"语言"）不进依据
    evidence_items, seen = [], {s for s, _ in picked}
    for h in hits[:5]:
        for score, sentence in _rank_sentences(h["text"], terms):
            if score < 2 or sentence in seen:
                continue
            seen.add(sentence)
            evidence_items.append(f"- {reference(h, meta)}：{sentence[:150]}")
            break
    evidence = "\n".join(evidence_items) or "（其余页面没有更具体的表述）"

    example = ""
    for h in hits[:5]:
        for s in _sentences(h["text"]):
            if any(mark in s for mark in ("#include", "printf", "scanf", ";", "=", "（", "(")) and len(s) <= 160:
                example = f"{s}（{reference(h, meta)}）"
                break
        if example:
            break

    label = _diagnosis_label(diagnosis)
    gap_map = {
        "未答": "你前面几轮没有具体作答，建议先抓住上面第一条定义，再回看对应页码。",
        "偏离": "你前面的回答偏离了这个知识点，最终结论以上面课件原文为准。",
        "部分": "你前面答对了一部分，上面几条依据正好补上没说到的那一步。",
        "命中": "你前面已经答到关键点，这里把课件里的完整表述再对齐一次。",
    }
    gap = gap_map.get(label, "")
    if dialogue:
        last = dialogue[-1]
        said = (last.get("user_answer") or "").strip()
        if said and gap:
            gap = f"你第{last.get('round_no')}轮回答「{said[:40]}」，诊断是「{label}」。" + gap

    # 小结不复述结论，改为"课件覆盖到哪、还缺哪"，避免同一句话出现两遍
    summary = (
        f"围绕这个问题，课件里能支撑的要点集中在上面标注的 {len(hits)} 页；"
        "如果还缺精度、取值范围或适用场景的对比，说明课件没有展开，可以再追问具体维度。"
    )

    blocks = [
        f"你最初问的是：「{question}」",
        f"【直接回答】\n{conclusion}",
        f"【课件依据】\n{evidence}",
    ]
    if example:
        blocks.append(f"【例子】\n{example}")
    if gap:
        blocks.append(f"【你卡在哪】\n{gap}")
    blocks.append(f"【小结】\n{summary}")
    blocks.append("（说明：以上按课件原文归纳；配置 LLM 后会改写成更连贯的讲解。）")

    return {"answer": "\n\n".join(blocks), "citations": _citations(hits, meta),
            "source": "extractive", "final": True}


def build_final_answer(question: str, hits: list[dict], meta: dict | None = None,
                       dialogue: list[dict] | None = None,
                       diagnosis=None) -> dict:
    """追问收尾（主动放弃或 3 轮结束）专用：必须回答最初的问题，而不是罗列原文。

    dialogue: [{round_no, question, user_answer, diagnosis}, ...]，来自 turn 表。
    diagnosis: 本轮诊断，dict {label,...} 或字符串标签，用于点出学生卡在哪。
    """
    if not hits:
        return {"answer": REJECT_TEXT, "citations": [], "source": "reject"}

    messages = [
        {"role": "system", "content": FINAL_SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"学生最初的问题：{question}\n\n"
            f"追问记录：\n{_dialogue_text(dialogue)}\n\n"
            f"课件片段：\n{_context(hits, meta)}\n\n"
            "请按系统要求给出最终解答。"
        )},
    ]
    text = chat(messages, max_tokens=800)   # 250–450 字中文，400 容易被截断
    if text:
        return {"answer": text, "citations": _citations(hits, meta), "source": "llm", "final": True}
    return _extractive_final(question, hits, meta, dialogue, diagnosis)
