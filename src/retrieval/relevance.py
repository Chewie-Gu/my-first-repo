"""拒答判定：这条问题到底该不该答（B 的 W3 任务）。

只用检索侧可解释的信号，不调模型：
- coverage：查询实义词中，有多少出现在 top1 块里；
- oov_ratio：查询实义词中，有多少在整个语料里一次都没出现过（df=0）。

12-06 在 264 块语料上实测（30 道课件内题 + 5 道范围外题）：

| 集合 | coverage 范围 | oov_ratio 范围 |
|---|---|---|
| 课件内 30 题 | 0.20 ~ 1.00 | 0.00 ~ 0.60 |
| 范围外 5 题 | 0.17 ~ 1.00 | 0.00 ~ 0.75 |

结论：**单看分数或覆盖率都分不开**（课件内也有 0.20，范围外也有 1.00）。
所以用「覆盖率低 + 生词多」两条同时成立才判低置信，宁可漏判也不错杀：

- 无召回 → 低置信
- coverage < 0.20 → 低置信（top1 几乎没覆盖问题里的词）
- coverage < 0.34 且 oov_ratio ≥ 0.60 → 低置信

按此规则 5 道范围外题拦下 2 道（动态规划、gdb），课件内 30 题 **0 误拦**。
更激进的门槛（oov ≥ 0.5）能拦 3 道，但会把第 12 题「两个整数相除为什么结果丢了小数」
判成范围外——课件内题被拒是硬伤，所以选择保守门槛。
漏掉的递归、段错误、C++ 引用属于「与课件用词重合」，需配 LLM 后由提示词兜住，
已在 docs/失败案例.md 记录。
"""

from retrieval.search import query_terms, tokenize

MIN_COVERAGE = 0.34
MIN_OOV_RATIO = 0.6
HARD_MIN_COVERAGE = 0.2


def _df_table(conn) -> list[set[str]]:
    """语料每个块的词表；264 块量级，一次读进内存即可。"""
    rows = conn.execute("SELECT body FROM chunks_fts").fetchall()
    return [set(row[0].split()) for row in rows]


def assess(conn, question: str, hits: list[dict]) -> dict:
    """返回 {low, coverage, oov_ratio, unknown, reason}；low=True 表示该拒答或转候选。"""
    terms = [t for t in query_terms(question) if len(t) >= 2]
    if not terms:
        return {"low": True, "coverage": 0.0, "oov_ratio": 1.0, "unknown": [],
                "reason": "问题里没有可检索的实义词"}
    if not hits:
        return {"low": True, "coverage": 0.0, "oov_ratio": 1.0, "unknown": [],
                "reason": "课件里一条相关片段都没召回"}

    docs = _df_table(conn)
    unknown = [t for t in terms if not any(t in d for d in docs)]
    oov_ratio = len(unknown) / len(terms)

    top_terms = set(tokenize(hits[0]["text"]).split())
    coverage = sum(1 for t in terms if t in top_terms) / len(terms)

    if coverage < HARD_MIN_COVERAGE:
        low, reason = True, "top1 几乎没有覆盖问题里的词"
    elif coverage < MIN_COVERAGE and oov_ratio >= MIN_OOV_RATIO:
        low, reason = True, "问题里生词多，且 top1 覆盖不足"
    else:
        low, reason = False, ""

    return {"low": low, "coverage": round(coverage, 3), "oov_ratio": round(oov_ratio, 3),
            "unknown": unknown, "reason": reason}
