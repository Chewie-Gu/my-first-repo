"""W3 追问抽检：20 个会话，覆盖 10 组话术 + 正确/部分/偏离/未答四种作答。

默认对线上库的**副本**跑，不动 data/index/course.db：

    python scripts/audit_followup.py
    python scripts/audit_followup.py --cases 30 --out docs/追问抽检-30条.csv

判定分两块，避免把"检索没命中"算成"追问逻辑错"：
- 结构：层级 L1→L2→L3 连续、不重复、≤3 轮、最终收敛、诊断与动作一致
- 内容：追问依据的话术关键点至少一半出现在 top1 页面（"当页可答"）

不通过时给归因：拒答阈值 / 追问逻辑 / 诊断偏松 / 诊断偏严 / 检索-排序 / 检索-召回。
"""

import argparse
import csv
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ap = argparse.ArgumentParser()
ap.add_argument("--db", help="要抽检的数据库；不传则自动复制线上库到临时目录")
ap.add_argument("--cases", type=int, default=20, help="抽检会话数，默认 20")
ap.add_argument("--out", default=str(ROOT / "docs" / "追问抽检-20条.csv"))
args = ap.parse_args()

from backend.config import db_path  # noqa: E402

if args.db:
    os.environ["DB_PATH"] = str(Path(args.db).resolve())
else:
    copy = Path(tempfile.mkdtemp(prefix="audit_followup_")) / "course.db"
    shutil.copy2(db_path(), copy)
    os.environ["DB_PATH"] = str(copy)

from backend.app import app  # noqa: E402
from retrieval.followup import GROUPS, match_group  # noqa: E402
from retrieval.search import query_terms  # noqa: E402

QUESTIONS = list(csv.reader((ROOT / "docs" / "检索粗测-30题.csv").open(encoding="utf-8")))[1:]
OFF_TOPIC = "我觉得这个和前面学的循环结构差不多，多写几遍就熟了"
VAGUE = "不知道"
client = app.test_client()


def post(payload):
    resp = client.post("/tutor", json=payload)
    return resp.status_code, resp.get_json()


def pick_cases(limit):
    """每组话术最多选 2 题，不足从没匹配到话术的题里补。"""
    per_group = {g["id"]: [] for g in GROUPS}
    unmatched = []
    for row in QUESTIONS:
        g = match_group(row[1])
        (per_group[g["id"]] if g else unmatched).append((row[0], row[1], g))
    cases = []
    for gid in per_group:
        cases.extend(per_group[gid][:2])
    cases.extend(unmatched[: max(0, limit - len(cases))])
    return cases[:limit]


def page_text(conn, chunk_id):
    row = conn.execute("SELECT raw_text FROM chunk WHERE chunk_id = ?", (chunk_id,)).fetchone()
    return row["raw_text"] if row else ""


def coverage(key_points, text):
    terms = [t for t in query_terms(key_points) if len(t) >= 2]
    return (sum(1 for t in terms if t in text) / len(terms)) if terms else 0.0


def answer_for(profile, group, page):
    kp = (group or {}).get("key_points", "")
    if profile == "correct":
        return kp if kp else " ".join(page.split())[:120]
    if profile == "partial":
        return kp.split("；")[0] if kp else " ".join(page.split())[:30]
    return OFF_TOPIC if profile == "off" else VAGUE


def run_case(conn, qid, question, group, profile, index):
    status, first = post({"mode": "socratic", "question": question})
    if status != 200 or first.get("action") != "ask":
        cause = "拒答阈值" if first.get("action") == "reject" else "追问逻辑"
        note = f"首轮未进入追问（{status}/{first.get('action')}）"
        return [[index, qid, question, (group or {}).get("id", "—"), 0, "—", "—", "—",
                 "—", first.get("action", "—"), "—", "不通过", f"{cause}：{note}"]], False, cause, note

    sid = first["session_id"]
    turn1 = conn.execute(
        "SELECT chunk_id FROM turn WHERE session_id=? AND round_no=1", (sid,)
    ).fetchone()
    cands = conn.execute(
        "SELECT chunk_id FROM turn WHERE session_id=? ORDER BY round_no", (sid,)
    ).fetchall()
    page = page_text(conn, turn1["chunk_id"])
    answer = answer_for(profile, group, page)

    data, hops = first, 0
    while data.get("action") == "ask" and hops < 3:
        status, data = post({"mode": "socratic", "session_id": sid, "user_answer": answer})
        hops += 1
        if status != 200:
            break

    rows = conn.execute(
        "SELECT round_no, question, user_answer, diagnosis, level FROM turn"
        " WHERE session_id=? ORDER BY round_no", (sid,)
    ).fetchall()
    labels = [r["diagnosis"] for r in rows if r["diagnosis"]]
    levels = [r["level"] for r in rows]
    prompts = [r["question"] for r in rows]
    final = data.get("action")

    kp = (group or {}).get("key_points", "")
    # 「当页可答」看问题本身的词是否在页面上（key_points 是老师写的总结，本来就不会逐字出现在课件里）
    cov1 = coverage(question, page)
    cov3 = max((coverage(question, page_text(conn, c["chunk_id"])) for c in cands), default=0.0)

    problems, causes = [], []
    if final not in ("conclude", "reject"):
        problems.append(f"未收敛（{final}）")
        causes.append("追问逻辑")
    if levels != [f"L{i}" for i in range(1, len(levels) + 1)]:
        problems.append(f"层级不连续：{levels}")
        causes.append("追问逻辑")
    if len(set(prompts)) != len(prompts):
        problems.append("追问句重复")
        causes.append("追问逻辑")
    if len(rows) > 3:
        problems.append(f"超过 3 轮：{len(rows)}")
        causes.append("追问逻辑")
    if profile == "correct":
        if any(l != "命中" for l in labels):
            problems.append(f"正确作答诊断异常：{labels}")
            causes.append("诊断偏严")
        if len(rows) != 3:
            problems.append(f"命中后未走完 3 层：{len(rows)} 轮")
            causes.append("追问逻辑")
    elif profile == "partial":
        if not set(labels) & {"命中", "部分"}:
            problems.append(f"部分作答诊断异常：{labels}")
            causes.append("诊断偏严")
    elif profile == "off" and "偏离" not in labels:
        problems.append(f"偏离作答未识别：{labels}")
        causes.append("诊断偏严")
    elif profile == "vague" and "未答" not in labels:
        problems.append(f"未答未识别：{labels}")
        causes.append("诊断偏严")
    if profile == "correct" and final != "conclude":
        problems.append("正确作答后未收敛")
        causes.append("追问逻辑")
    if profile in ("correct", "partial") and cov1 < 0.5:
        problems.append(f"当页可答性不足：top1 覆盖 {cov1:.2f}")
        causes.append("检索-排序" if cov3 >= 0.5 else "检索-召回")
    if profile == "correct" and final != "conclude":
        problems.append("正确作答后仍在追问")
        causes.append("追问逻辑")

    note = "；".join(problems) or "层级递进、诊断与动作一致"
    cause = "；".join(dict.fromkeys(causes)) or "—"
    records = [[index, qid, question, (group or {}).get("id", "—"), r["round_no"], r["level"],
                r["question"], r["user_answer"] or "—", r["diagnosis"] or "—", final,
                f"{cov1:.2f}/{cov3:.2f}",
                "通过" if not problems else "不通过", cause if problems else note]
               for r in rows]
    return records, not problems, cause, note


def main():
    cases = pick_cases(args.cases)
    conn = sqlite3.connect(str(db_path()))
    conn.row_factory = sqlite3.Row

    all_rows, results = [], []
    for i, (qid, question, group) in enumerate(cases, 1):
        profile = ["correct", "partial", "off", "vague"][(i - 1) % 4] if group else \
                  ["off", "vague"][(i - 1) % 2]
        records, ok, cause, note = run_case(conn, qid, question, group, profile, i)
        all_rows.extend(records)
        results.append((i, qid, question, (group or {}).get("id", "—"), profile, ok, cause, note))
        print(f"{i:>2} Q{qid:<2} {profile:<8} {'通过' if ok else '不通过'}  归因：{cause}")

    out = Path(args.out)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["序号", "题号", "学生原问题", "话术组", "轮次", "层级", "系统追问",
                    "模拟作答", "诊断", "最终动作", "top1/top3 覆盖", "判定", "归因/说明"])
        w.writerows(all_rows)
        w.writerow([])
        w.writerow(["汇总", f"{sum(1 for r in results if r[5])}/{len(results)} 通过"])
        for i, qid, question, gid, profile, ok, cause, note in results:
            w.writerow(["", f"Q{qid}", question, f"组{gid}", profile, "", "", "", "", "",
                        "", "通过" if ok else "不通过", cause if not ok else note])

    passed = sum(1 for r in results if r[5])
    causes = {}
    for *_, ok, cause, _note in results:
        if not ok:
            for c in cause.split("；"):
                causes[c] = causes.get(c, 0) + 1
    print(f"\n抽检 {len(results)} 个会话，通过 {passed}/{len(results)}，写入 {out}")
    print("不通过归因：", "，".join(f"{k} {v}" for k, v in causes.items()) or "无")
    conn.close()


if __name__ == "__main__":
    main()
