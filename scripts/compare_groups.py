"""读 docs/试用记录表.csv，输出「追问组 vs 直答组」的对比表。

用法：
    python scripts/compare_groups.py
    python scripts/compare_groups.py --csv docs/试用记录表.csv --out docs/对照结果.csv

口径见 docs/实验设计.md 第六节；样本 <20 条只给描述统计，不做显著性检验。
"""

import argparse
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _num(value, default=None):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    return [
        {k: (v or "").strip() for k, v in row.items()}
        for row in rows
        if (row.get("实验组") or "").strip() in ("追问", "直答")
    ]


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"题目数": 0}

    hit = sum(1 for r in rows if r["最终诊断"] == "命中")
    correct = sum(1 for r in rows if r["是否答对"] == "是")
    cited = [r for r in rows if r["引用是否正确"] in ("是", "否")]
    cite_ok = sum(1 for r in cited if r["引用是否正确"] == "是")
    dropped = sum(1 for r in rows if r["是否放弃"] == "是")
    rounds = [_num(r["轮次数"]) for r in rows if _num(r["轮次数"]) is not None]
    secs = [_num(r["耗时秒"]) for r in rows if _num(r["耗时秒"]) is not None]
    scores = [_num(r["主观评分"]) for r in rows if _num(r["主观评分"]) is not None]

    return {
        "题目数": n,
        "受试人数": len({r["受试者编号"] for r in rows}),
        "先答率": hit / n,
        "答对率": correct / n,
        "引用正确率": cite_ok / len(cited) if cited else None,
        "平均轮次": sum(rounds) / len(rounds) if rounds else None,
        "放弃率": dropped / n,
        "平均耗时秒": sum(secs) / len(secs) if secs else None,
        "平均评分": sum(scores) / len(scores) if scores else None,
    }


def fmt(value, pct=False) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%" if pct else f"{value:.2f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "docs" / "试用记录表.csv"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "对照结果.csv"))
    args = ap.parse_args()

    rows = load(Path(args.csv))
    groups = {"追问": summarize([r for r in rows if r["实验组"] == "追问"]),
              "直答": summarize([r for r in rows if r["实验组"] == "直答"])}
    if not rows:
        print("记录表里还没有数据（只有示例行）。先按 docs/实验设计.md 采数据。")
        return

    metrics = [("题目数", False), ("受试人数", False), ("先答率", True), ("答对率", True),
               ("引用正确率", True), ("平均轮次", False), ("放弃率", True),
               ("平均耗时秒", False), ("平均评分", False)]
    lines = [["指标", "追问组", "直答组", "差值（追问-直答）"]]
    print(f"{'指标':<10}{'追问组':>10}{'直答组':>10}{'差值':>12}")
    for name, pct in metrics:
        a, b = groups["追问"].get(name), groups["直答"].get(name)
        diff = None
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            diff = a - b
        print(f"{name:<10}{fmt(a, pct):>10}{fmt(b, pct):>10}{fmt(diff, pct):>12}")
        lines.append([name, fmt(a, pct), fmt(b, pct), fmt(diff, pct)])

    total = groups["追问"].get("题目数", 0) + groups["直答"].get("题目数", 0)
    if total < 40:
        print(f"\n注意：目前只有 {total} 条有效记录（目标 200 条），数字只能当趋势看，不能写进结论。")

    out = Path(args.out)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerows(lines)
        w.writerow([])
        w.writerow(["说明", "样本 <20 条/组时不做显著性检验；差值正负不代表显著"])
    print(f"\n已写入：{out}")


if __name__ == "__main__":
    main()
