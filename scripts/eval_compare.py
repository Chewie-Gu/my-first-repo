"""对比基线 search() 与改进版 search_improved() 在同一份课件、同一套题上的命中率。

评测索引与产品索引必须同源：直接复用 backend/parser.py，
否则「评测用的块」和「/upload 入库的块」不是同一批数据，数字对不上。

运行：
    python scripts/eval_compare.py
"""

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from backend.parser import parse_pptx  # noqa: E402
from retrieval.search import add_chunks, init_index, search, search_improved  # noqa: E402


def build_chunks():
    """[(chunk_id, course, slide_no, text)]，规则与 /upload 完全一致（含备注）。"""
    chunks = []
    for path in sorted((ROOT / "testPPT").glob("*.pptx")):
        for p in parse_pptx(path):
            chunks.append((len(chunks) + 1, p["course"], p["slide_no"], p["text"]))
    return chunks


def ref_pages(ref: str) -> set[str]:
    """参考答案支持多页："第1章-25/26/27" → {第1章-25, 第1章-26, 第1章-27}。"""
    chapter, pages = ref.split("-", 1)
    return {f"{chapter}-{p}" for p in pages.split("/")}


def hit_stats(fn, conn, questions):
    """同时算两套口径：严格只认主答案页（参考里的第一个页码），宽松认整个可接受页集合。"""
    strict1 = top1 = top3 = 0
    missed = []
    for q in questions:
        chapter, pages = q[2].split("-", 1)
        refs = {f"{chapter}-{p}" for p in pages.split("/")}
        primary = f"{chapter}-{pages.split('/')[0]}"
        hits = fn(conn, q[1], 3)
        locs = [f"{h['course']}-{h['slide_no']}" for h in hits]
        if locs and locs[0] == primary:
            strict1 += 1
        if locs and locs[0] in refs:
            top1 += 1
        if refs & set(locs):
            top3 += 1
        else:
            missed.append(q[0])
    return strict1, top1, top3, missed


def main() -> None:
    chunks = build_chunks()
    conn = init_index()
    add_chunks(conn, chunks)

    questions = list(csv.reader((ROOT / "docs" / "检索粗测-30题.csv").open(encoding="utf-8")))[1:]

    t1a, l1a, t3a, miss_a = hit_stats(search, conn, questions)
    t1b, l1b, t3b, miss_b = hit_stats(search_improved, conn, questions)

    print(f"文本块：{len(chunks)}   题目：{len(questions)}")
    print("口径：严格 = top1 必须是主答案页；宽松 = top1 落在可接受页集合内")
    print(f"{'':12}{'严格top1':>10}{'宽松top1':>10}{'top3':>8}{'未召回':>8}")
    print(f"{'基线 FTS5':12}{t1a:>10}/30{l1a:>8}/30{t3a:>6}/30{len(miss_a):>7} 题")
    print(f"{'W1改进版':12}{t1b:>10}/30{l1b:>8}/30{t3b:>6}/30{len(miss_b):>7} 题")
    print(f"增益：严格 +{t1b - t1a}，宽松 +{l1b - l1a}，top3 +{t3b - t3a}")
    print("注：本表对比的是 W1 的 improved 策略；自写 BM25 / BM25+同义见 scripts/compare_scorers.py")
    print(f"\n基线未召回：{','.join(miss_a) or '无'}")
    print(f"改进后未召回：{','.join(miss_b) or '无'}")

    print("\n逐题对比（序号 | 参考答案 | 基线top1 | 改进top1 | 改进top3是否含答案）")
    in3_ids = set()
    for q in questions:
        refs = ref_pages(q[2])
        a = search(conn, q[1], 3)
        b = search_improved(conn, q[1], 3)
        la = f"{a[0]['course']}-{a[0]['slide_no']}" if a else "无"
        lb = f"{b[0]['course']}-{b[0]['slide_no']}" if b else "无"
        hit3 = bool(refs & {f"{h['course']}-{h['slide_no']}" for h in b})
        if hit3:
            in3_ids.add(q[0])
        print(f"{q[0]:>2} | {q[2]:>14} | {la:>10} | {lb:>10} | {'是' if hit3 else '否'}")

    # 口径自检：逐题「top3=是」的题号集合，必须正好等于汇总里「未召回」的补集，
    # 避免出现同一题既记未召回、逐题又标 top3=是 的矛盾。
    all_ids = {q[0] for q in questions}
    ok = in3_ids == all_ids - set(miss_b)
    print(f"\n口径自检：{'通过' if ok else '不通过'}")
    if not ok:
        print(f"  逐题判定 top3=是：{sorted(in3_ids)}")
        print(f"  汇总判定未召回：{sorted(miss_b)}")


if __name__ == "__main__":
    main()
