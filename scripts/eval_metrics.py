"""四个产品指标：先答率 / 平均轮次 / 放弃率 / 引用正确率。

数据全部来自线上真实落库（turn / session 表），不另造数据。
引用正确率需要题目与参考答案的对照表（docs/检索粗测-30题.csv），
按题干文本匹配；匹配不到的轮次不计入分母，但会单独报数量。

运行：
    python scripts/eval_metrics.py
    python scripts/eval_metrics.py --db data/index/course.db
"""

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from backend import db  # noqa: E402

QUESTIONS = ROOT / "docs" / "检索粗测-30题.csv"


def _norm(text: str) -> str:
    """题干归一：去空白、去结尾问号，避免因为标点差异匹配不上。"""
    return "".join(text.split()).rstrip("？?。.")


def load_refs() -> dict[str, set[str]]:
    """题干 → 可接受答案页集合，如 {'C程序从编写到运行要经过哪几步': {'第1章-14','第1章-23'}}。"""
    refs = {}
    with QUESTIONS.open(encoding="utf-8") as fh:
        rows = list(csv.reader(fh))[1:]
    for row in rows:
        if len(row) < 3 or "-" not in row[2]:
            continue
        chapter, pages = row[2].split("-", 1)
        refs[_norm(row[1])] = {f"{chapter}-{p.strip()}" for p in pages.split("/")}
    return refs


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} = {part / whole * 100:.1f}%" if whole else "0/0（无样本）"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", help="数据库路径，默认取 config.db_path()")
    args = ap.parse_args()

    conn = db.init_db(args.db)
    sessions = conn.execute("SELECT * FROM session").fetchall()
    turns = conn.execute("SELECT * FROM turn ORDER BY session_id, round_no").fetchall()
    chunk_ids = [t["chunk_id"] for t in turns if t["chunk_id"] is not None]
    loc = {}
    if chunk_ids:
        marks = ",".join("?" * len(chunk_ids))
        for r in conn.execute(
            f"SELECT chunk_id, course, slide_no FROM chunk WHERE chunk_id IN ({marks})", chunk_ids
        ):
            loc[r["chunk_id"]] = f"{r['course']}-{r['slide_no']}"
    conn.close()

    total_turns = len(turns)
    print(f"样本：会话 {len(sessions)} 个，提问 {total_turns} 轮")
    if not total_turns:
        print("\n库里还没有提问记录。先让人用页面真实问 30–40 题，再跑这个脚本。")
        print("（追问功能上线前先采一批，可以作为『追问前基线』）")
        return

    # 1. 先答率：有作答且诊断命中的轮次 / 全部提问轮次
    answered_hit = sum(1 for t in turns if (t["user_answer"] or "").strip() and t["diagnosis"] == "命中")
    answered = sum(1 for t in turns if (t["user_answer"] or "").strip())
    print(f"\n先答率      {pct(answered_hit, total_turns)}   （有作答 {answered} 轮）")

    # 2. 平均轮次：每个会话走到第几轮，再取平均
    rounds = {}
    for t in turns:
        rounds[t["session_id"]] = max(rounds.get(t["session_id"], 0), t["round_no"])
    avg_round = sum(rounds.values()) / len(rounds) if rounds else 0
    print(f"平均轮次    {avg_round:.2f} 轮/会话   （{len(rounds)} 个会话）")

    # 3. 放弃率：非 active 状态的会话占比
    dropped = sum(1 for s in sessions if s["status"] != "active")
    print(f"放弃率      {pct(dropped, len(sessions))}")

    # 4. 引用正确率：引用页是否落在该题的可接受答案集合里
    refs = load_refs()
    checked = correct = unmatched = 0
    for t in turns:
        if t["chunk_id"] is None:
            continue
        wanted = refs.get(_norm(t["question"]))
        if not wanted:
            unmatched += 1
            continue
        checked += 1
        if loc.get(t["chunk_id"]) in wanted:
            correct += 1
    print(f"引用正确率  {pct(correct, checked)}   （题目未在对照表里：{unmatched} 轮）")

    print("\n口径说明：")
    print("- 先答率的分母是全部提问轮次，分子要求同时有作答且 diagnosis=命中")
    print("- 平均轮次按会话取最大 round_no，再对所有会话求平均")
    print("- 放弃率按 session.status 判断，非 active 即视为未完成")
    print("- 引用正确率只统计『题干能在 30 题对照表里匹配到』且有引用的轮次")


if __name__ == "__main__":
    main()
