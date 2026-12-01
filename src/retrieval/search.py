"""检索模块：中文分词 + FTS5 虚表 + 可插拔排序。

给 B 的后端和 C 的前端调用，接口只有三个：
    conn = init_index()          # 建表（真实场景传 db 文件路径）
    add_chunks(conn, chunks)     # 灌入课件片段
    rows = search(conn, "数组越界会怎样", top_k=3, scorer="fts5")

scorer 是排序策略名，当前可选：
    "fts5"      FTS5 内置 bm25()，W1 的基线
    "improved"  W1 改进版：停用词 + 同义词扩展 + 覆盖度优先 + 长度惩罚
    "my_bm25"   W2 自写标准 BM25：IDF / 词频 / 长度归一化，不调用 FTS5 的 bm25()

返回的每一行是 dict：
    {"chunk_id": 3, "course": "第3章 数组", "slide_no": 18,
     "text": "访问越界下标不会报错……", "score": -2.081}
score 为负、越小越相关（各策略保持同一符号约定，方便对比）。
"""

import math
import re
import sqlite3

import jieba

# BM25 的两个自由参数，先取文献默认值，W2 之后可以做网格搜索微调
BM25_K1 = 1.2
BM25_B = 0.75

# 保留中文、字母、数字，其余符号当分隔符丢掉
KEEP = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")

# 排序策略注册表：加一种新算法 = 写一个函数 + 挂一个 @register_scorer("名字")，
# 调用方只改 scorer 参数，不用碰其它代码。对比实验就是在这里换名字。
SCORERS: dict[str, callable] = {}


def register_scorer(name: str):
    def deco(fn):
        SCORERS[name] = fn
        return fn

    return deco



def tokenize(text: str) -> str:
    """jieba 切词后用空格拼接 —— FTS5 只认空格分隔的 token，中文不切词几乎检不出。"""
    return " ".join(t for t in jieba.cut(text) if KEEP.fullmatch(t))


def init_index(db_path: str = ":memory:") -> sqlite3.Connection:
    """建 FTS5 虚表并返回连接。db_path 传文件路径就落盘，传 :memory: 就只在内存里。"""
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            chunk_id UNINDEXED,
            course,
            slide_no UNINDEXED,
            body,
            raw      UNINDEXED
        )
        """
    )
    return conn


def add_chunks(conn: sqlite3.Connection, chunks) -> None:
    """chunks 为 [(chunk_id, course, slide_no, text), ...]，text 是原始中文，这里负责分词。"""
    conn.executemany(
        "INSERT INTO chunks_fts (chunk_id, course, slide_no, body, raw) VALUES (?, ?, ?, ?, ?)",
        [(cid, course, slide_no, tokenize(text), text) for cid, course, slide_no, text in chunks],
    )
    conn.commit()


def search(conn: sqlite3.Connection, query: str, top_k: int = 3, scorer: str = "fts5") -> list[dict]:
    """统一入口：按 scorer 选择排序策略，返回结构与各策略一致。"""
    if scorer not in SCORERS:
        raise ValueError(f"未知 scorer：{scorer}，可选：{', '.join(SCORERS)}")
    return SCORERS[scorer](conn, query, top_k)


@register_scorer("fts5")
def _fts5_search(conn: sqlite3.Connection, query: str, top_k: int = 3) -> list[dict]:
    """W1 基线：查询也走同一套分词，多个词之间用 OR，再靠 bm25 排序取前 top_k。"""
    terms = tokenize(query).split()
    if not terms:
        return []
    match_expr = " OR ".join(terms)
    sql = """
        SELECT chunk_id, course, slide_no, raw, bm25(chunks_fts) AS score
        FROM chunks_fts
        WHERE chunks_fts MATCH ?
        ORDER BY score
        LIMIT ?
    """
    rows = conn.execute(sql, (match_expr, top_k)).fetchall()
    return [
        {"chunk_id": cid, "course": course, "slide_no": slide_no, "text": raw, "score": score}
        for cid, course, slide_no, raw, score in rows
    ]


def _idf(df: int, n_docs: int) -> float:
    """IDF：词越稀有分越高；+1 保证结果非负，避免常见词把分数拉成负数。"""
    return math.log((n_docs - df + 0.5) / (df + 0.5) + 1)


def _tf_component(tf: int, dl: int, avgdl: float) -> float:
    """词频饱和：同一个词出现 10 次的贡献远小于 1 次的 10 倍；dl 是块长度。"""
    if tf == 0:
        return 0.0
    return tf * (BM25_K1 + 1) / (tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl))


def _load_docs(conn: sqlite3.Connection) -> list[dict]:
    """把整张虚表的 body 读进内存，切成词表。265 个块的量级，一次性读最省事。"""
    rows = conn.execute("SELECT chunk_id, course, slide_no, body, raw FROM chunks_fts").fetchall()
    docs = []
    for cid, course, slide_no, body, raw in rows:
        terms = body.split()
        docs.append(
            {"chunk_id": cid, "course": course, "slide_no": slide_no, "terms": terms, "dl": len(terms), "text": raw}
        )
    return docs


def _bm25_rank(conn: sqlite3.Connection, weighted: dict[str, float], top_k: int) -> list[dict]:
    """BM25 打分核心。weighted 是「词 → 权重」：原词 1.0，同义词扩展 0.5。"""
    if not weighted:
        return []
    docs = _load_docs(conn)
    if not docs:
        return []
    n_docs = len(docs)
    avgdl = sum(d["dl"] for d in docs) / n_docs

    # df：每个词在多少个块里出现过
    df = {t: sum(1 for d in docs if t in d["terms"]) for t in weighted}
    idf = {t: _idf(df[t], n_docs) for t in weighted}

    scored = []
    for d in docs:
        total = 0.0
        for t, w in weighted.items():
            if df[t] == 0:
                continue
            total += w * idf[t] * _tf_component(d["terms"].count(t), d["dl"], avgdl)
        if total > 0:
            scored.append((total, d))

    # 与其它策略保持同一符号约定：score 为负、越小越相关
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {"chunk_id": d["chunk_id"], "course": d["course"], "slide_no": d["slide_no"], "text": d["text"], "score": -total}
        for total, d in scored[:top_k]
    ]


@register_scorer("my_bm25")
def _my_bm25_search(conn: sqlite3.Connection, query: str, top_k: int = 3) -> list[dict]:
    """W2：标准 BM25，只用查询词本身，不做任何扩展。

    IDF  = log((N - df + 0.5) / (df + 0.5) + 1)
    TF   = tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / avgdl))
    得分 = Σ IDF × TF         k1 = 1.2, b = 0.75
    """
    return _bm25_rank(conn, {t: 1.0 for t in query_terms(query)}, top_k)


@register_scorer("my_bm25_syn")
def _my_bm25_syn_search(conn: sqlite3.Connection, query: str, top_k: int = 3) -> list[dict]:
    """标准 BM25 + 同义词扩展：扩展词按 0.5 权重参与，专治「学生用词 ≠ 课件用词」。"""
    terms = query_terms(query)
    weighted: dict[str, float] = {t: 1.0 for t in terms}
    for t in terms:
        for syn in SYNONYMS.get(t, []):
            weighted.setdefault(syn, SYN_WEIGHT)
    return _bm25_rank(conn, weighted, top_k)



# ── 改进版：停用词 + 覆盖度 + 长度归一化 ──────────────────────────
# 背景（W1 基线实测）：top1 只有 47%，且 5 道题 top3 都没召回。
# 原因有三条，这里各改一处：
#   1. 问句里的"为什么/怎么/会"在课件里到处都是，参与匹配会把无关页顶上来 → 停用词
#   2. 只看 bm25 词频，命中 1 个词的短页能压过命中 4 个词的长页 → 覆盖度优先
#   3. 长页词多、词频高，天然占便宜（第3章-55页出现在 7 道题里）→ 分数除以页长平方根

STOPWORDS = {
    "为什么", "什么", "怎么", "怎样", "如何", "哪些", "哪个", "多少", "几步", "哪几",
    "区别", "关系", "之间", "时候", "情况", "作用", "分别", "一下", "代表", "一般",
    "是", "的", "和", "与", "或", "会", "能", "要", "在", "有", "里", "中", "上下",
    "吗", "呢", "吧", "这", "那", "个", "就", "都", "还", "也", "把", "被", "从", "到",
    "哪", "了", "过", "着", "两个", "几", "步", "属于", "通常", "可以", "需要", "应该",
}

# 课件里用表格/代码表达、学生却用概念词提问 —— 这类"词汇不匹配"排序怎么调都救不回来，
# 只能给概念词挂上页面里真正出现的词。只在同义/近义范围内扩展，不做自由联想。
SYNONYMS = {
    "相除": ["除法", "除"],
    "除": ["除法", "相除"],
    "小数": ["float", "浮点", "浮点型"],
    "整数": ["int", "整型"],
    "转义字符": ["反斜杠", "转义"],
    "反斜杠": ["转义字符", "转义"],
    "流程": ["步骤", "编译", "连接", "运行", "调试"],
    "执行流程": ["编译", "连接", "运行", "调试"],
    "字符": ["字母", "ASCII"],
    "ascii": ["字符", "字母", "65"],
    "ascii码": ["字符", "字母", "65"],
}
SYN_WEIGHT = 0.5          # 扩展词的权重：命中它只算命中半个原词


def query_terms(query: str) -> list[str]:
    """切词后去掉停用词和单字母噪声（C、A、n、t 这类在代码页里满屏都是）。"""
    tokens = [t for t in jieba.cut(query) if KEEP.fullmatch(t)]
    return [t for t in tokens if t not in STOPWORDS and not (len(t) == 1 and t.isascii())]


@register_scorer("improved")
def search_improved(conn: sqlite3.Connection, query: str, top_k: int = 3) -> list[dict]:
    """W1 改进版：覆盖度为主、bm25/页长 为辅。返回结构与 search() 完全一致。"""
    terms = query_terms(query)
    if not terms:
        return []

    # 原词权重 1，同义词权重 0.5；覆盖度按权重和计
    weighted: dict[str, float] = {t: 1.0 for t in terms}
    for t in terms:
        for syn in SYNONYMS.get(t, []):
            if syn not in weighted:
                weighted[syn] = SYN_WEIGHT
    total_weight = sum(weighted.values())
    match_terms = list(weighted)

    # 先多取候选（上限 80），再在内存里重排
    sql = """
        SELECT chunk_id, course, slide_no, raw, body, bm25(chunks_fts) AS score
        FROM chunks_fts
        WHERE chunks_fts MATCH ?
        ORDER BY score
        LIMIT 80
    """
    rows = conn.execute(sql, (" OR ".join(match_terms),)).fetchall()

    ranked = []
    for chunk_id, course, slide_no, raw, body, bm25_score in rows:
        body_terms = set(body.split())
        coverage = sum(w for t, w in weighted.items() if t in body_terms) / total_weight
        length_penalty = max(len(body_terms), 1) ** 0.5
        bonus = -bm25_score / length_penalty    # bm25 是负数，取反后越大越相关
        ranked.append((coverage + 0.1 * bonus, chunk_id, course, slide_no, raw, bm25_score))

    ranked.sort(key=lambda x: x[0], reverse=True)
    return [
        {"chunk_id": cid, "course": course, "slide_no": slide_no, "text": raw, "score": bm}
        for _, cid, course, slide_no, raw, bm in ranked[:top_k]
    ]


# 自测用样本，真实场景由 B 的解析结果替代
SAMPLE_CHUNKS = [
    (1, "第3章 数组", 12, "数组是一组相同类型元素的集合，元素在内存中连续存放。"),
    (2, "第3章 数组", 14, "数组下标从 0 开始，最后一个元素的下标是长度减 1。"),
    (3, "第3章 数组", 18, "访问越界下标不会报错，但会读到其他变量的内存，属于未定义行为。"),
    (4, "第4章 指针", 6, "指针变量存放的是另一个变量的地址，通过 * 运算符可以取到该地址上的值。"),
    (5, "第4章 指针", 9, "数组名在多数表达式中会退化为指向首元素的指针。"),
    (6, "第5章 函数", 4, "函数调用时实参按值传递给形参，形参的修改不会影响实参。"),
    (7, "第5章 函数", 11, "若要在函数内修改外部变量，需要传入该变量的地址。"),
    (8, "第6章 结构体", 3, "结构体把多个不同类型的数据打包成一个整体，用 . 访问成员。"),
]


if __name__ == "__main__":
    opts = [r[0] for r in sqlite3.connect(":memory:").execute("pragma compile_options")]
    print("FTS5 可用:", any("ENABLE_FTS5" in o for o in opts))
    print("已注册的排序策略:", ", ".join(SCORERS))

    conn = init_index()
    add_chunks(conn, SAMPLE_CHUNKS)
    for q in ["数组越界会怎样", "指针和数组的关系", "函数里改了参数为什么不生效"]:
        print(f"\n查询：{q}")
        for name in ("fts5", "improved"):
            hits = search(conn, q, scorer=name)
            top = hits[0] if hits else None
            if top:
                print(f"  [{name:8}] #{top['chunk_id']} {top['course']} "
                      f"第{top['slide_no']}页  {top['text'][:18]}")
            else:
                print(f"  [{name:8}] 无结果")
