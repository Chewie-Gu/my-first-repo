"""第 5 步：诊断学生作答，输出四类标签：命中 / 部分 / 偏离 / 未答。

判定只用可解释的信号，不调模型：
- 未答：空、太短、或明确说"不知道/不会/没学"；
- 命中 / 部分 / 偏离：看学生答案覆盖了多少"这轮问题 + 话术关键点"里的实义词；
  另外，答案里出现当页原文的词（如类型名 float）时，短答案直接算命中。

阈值是经验值（0.5 / 0.3），先用 10 组话术的人工作答校准，W4 用试用数据再调。
"""

from retrieval.search import SYNONYMS, query_terms

VAGUE = {"不知道", "不会", "不清楚", "不懂", "不明白", "没学", "没学过", "忘了",
         "不记得", "没印象", "随便", "没有", "无"}

HIT_THRESHOLD = 0.5
PARTIAL_THRESHOLD = 0.3


def _terms(text: str | None) -> set[str]:
    """实义词：复用检索的切词与停用词，避免「的/了/是」把覆盖率虚抬。"""
    if not text:
        return set()
    return {t for t in query_terms(text) if len(t) >= 2 or t.isdigit()}


def _expand(terms: set[str]) -> set[str]:
    """把查询词按同义词表扩展，学生用「小数」也能对上「float」。"""
    expanded = set(terms)
    for t in terms:
        expanded.update(SYNONYMS.get(t, []))
    return expanded


def diagnose(question: str, user_answer: str | None, key_points: str | None = None,
             hit_text: str | None = None) -> dict:
    """返回 {label, coverage, matched, missing, reason}，label ∈ 命中/部分/偏离/未答。

    两个信号取较大者：
    - coverage：答案覆盖了多少「本轮问题 + 话术关键点」里的实义词；
    - precision：答案里的实义词有多少出现在当页原文（短答案时权重更高）。
    阈值 0.5 / 0.3 是经验值，W4 用试用数据再调。
    """
    answer = (user_answer or "").strip()
    if len(answer) < 2 or answer in VAGUE:
        return {"label": "未答", "coverage": 0.0, "matched": [], "missing": [],
                "reason": "没有给出有效作答"}

    q_terms = _expand({t for t in query_terms(question) if len(t) >= 2})
    kp_terms = _expand({t for t in query_terms(key_points or "") if len(t) >= 2})
    # 有「话术关键点」时以它为准：追问句本身含模板词（"先别急""差一点"），会把判定带偏
    core = kp_terms if kp_terms else q_terms
    bonus = q_terms - core
    answer_terms = _terms(answer)
    page_terms = _expand(_terms(hit_text))

    matched_core = sorted(t for t in core if t in answer)
    matched_bonus = sorted(t for t in bonus if t in answer)
    if core:
        coverage = min((len(matched_core) + 0.5 * len(matched_bonus)) / len(core), 1.0)
    else:
        coverage = 0.0

    precision = (len(answer_terms & page_terms) / len(answer_terms)) if answer_terms else 0.0
    # 短答案（一个类型名、一个数字）只要在当页出现就算命中，长答案只给 0.8 权重
    score = max(coverage, precision if len(answer_terms) <= 3 else 0.8 * precision)
    missing = sorted(t for t in core if t not in answer)

    # 关键点命中 2 个以上且覆盖率过 0.35，也按命中算（中文作答很少逐字复述）
    hit = score >= HIT_THRESHOLD or (len(matched_core) >= 2 and coverage >= 0.35)
    if hit:
        label, reason = "命中", f"关键点覆盖 {len(matched_core)}/{len(core)}"
    elif score >= PARTIAL_THRESHOLD or matched_core:
        label, reason = "部分", f"只覆盖一部分，还差：{'、'.join(missing[:3]) or '关键结论'}"
    else:
        label, reason = "偏离", "答案内容与本轮问题对不上"

    return {"label": label, "coverage": round(coverage, 3),
            "matched": matched_core + matched_bonus, "missing": missing, "reason": reason}
