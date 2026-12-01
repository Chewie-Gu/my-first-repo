"""生成 `docs/BM25对比表.csv`：同一份课件、同一套 30 题，三个检索策略的逐题排名对比。

运行：
    python scripts/compare_scorers.py

排名口径：允许答案有多页（"第3章-57/58/59"），取可接受页集合中出现的最前名次；
在 top-10 里都找不到记「未召回」。名次只反映排序，不改动检索逻辑。
"""

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_compare  # noqa: E402
from retrieval.search import add_chunks, init_index, search  # noqa: E402

SCORERS = [("FTS5", "fts5"), ("BM25", "my_bm25"), ("BM25+同义", "my_bm25_syn")]

# 人工归因：只写排名发生变化的题，其余留「—」
REASONS = {
    1: "正确页文字少且与「编写编译运行」用词不一致，两种引擎都只看字面，均未召回",
    6: "去掉「为什么/作用」后 getchar 的 IDF 很高，长页无法再压过它",
    10: "第3章-55 长页被 IDF 与长度归一化同时压下去，自增运算符页浮上来",
    12: "课件写「整数除整数」，学生问「丢了小数」，词汇不匹配；BM25 把答案从第 7 位提到第 3 位，仍未进第一",
    15: "短页（第3章-50）不再被 dl/avgdl 惩罚，从第 3 位升到第 1 位",
    16: "课件写「ASCII 码表」，学生问「关系」，只能靠术语表，打分救不回来",
    20: "自写版无同义词扩展；叠加同义词后权重 0.2 仍不足，正确页被第3章-18 挤掉",
    27: "第5章-12 与第5章-17 长度接近，前者词频更高，IDF 区分不开",
    28: "长页（第5章-47）被长度归一化拉下来，正确页第5章-25 升到第一",
    30: "第3章-55 让位后，break/continue 页（第5章-47）从第 2 位升到第 1 位",
}


def rank_of(hits, refs: set[str]) -> int | str:
    for i, h in enumerate(hits, 1):
        if f"{h['course']}-{h['slide_no']}" in refs:
            return i
    return "未召回"


def main() -> None:
    chunks = eval_compare.build_chunks()
    conn = init_index()
    add_chunks(conn, chunks)
    questions = list(csv.reader((ROOT / "docs" / "检索粗测-30题.csv").open(encoding="utf-8")))[1:]

    rows = []
    summary = {name: [0, 0, 0, 0] for name, _ in SCORERS}  # 严格top1 / 宽松top1 / top3 / 未召回
    for q in questions:
        chapter, pages = q[2].split("-", 1)
        refs = {f"{chapter}-{p}" for p in pages.split("/")}
        primary = f"{chapter}-{pages.split('/')[0]}"
        ranks = {}
        for name, scorer in SCORERS:
            hits = search(conn, q[1], 10, scorer=scorer)
            r = rank_of(hits, refs)
            ranks[name] = r
            if r == 1 and hits and f"{hits[0]['course']}-{hits[0]['slide_no']}" == primary:
                summary[name][0] += 1
            if r == 1:
                summary[name][1] += 1
            if isinstance(r, int) and r <= 3:
                summary[name][2] += 1
            if r == "未召回":
                summary[name][3] += 1

        base = ranks["FTS5"]
        bm = ranks["BM25"]
        if base == bm:
            change = "持平"
        elif base == "未召回":
            change = f"新召回（第{bm}位）"
        elif bm == "未召回":
            change = "变差：未召回"
        elif bm < base:
            change = f"提前 {base - bm} 位"
        else:
            change = f"退后 {bm - base} 位"

        note = REASONS.get(int(q[0]), "—") if change != "持平" else "—"
        rows.append([q[0], q[1], q[2], base, bm, ranks["BM25+同义"], change, note])

    out = ROOT / "docs" / "BM25对比表.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "问题", "可接受答案页", "FTS5_名次", "自写BM25_名次",
                    "BM25同义_名次", "变化(FTS5→BM25)", "归因"])
        w.writerows(rows)
        w.writerow([])
        w.writerow(["汇总", "策略", "严格top1", "宽松top1", "top3", "top10未召回"])
        for name, _ in SCORERS:
            s = summary[name]
            w.writerow(["", name, s[0], s[1], s[2], s[3]])

    print(f"文本块 {len(chunks)}，题目 {len(questions)}，写入 {out}")
    for name, _ in SCORERS:
        s = summary[name]
        print(f"  {name:10} 严格top1 {s[0]:>2}/30   宽松top1 {s[1]:>2}/30   top3 {s[2]:>2}/30   未召回 {s[3]}")


if __name__ == "__main__":
    main()
