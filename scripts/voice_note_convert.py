"""把语音笔记组给的任意带时间戳文件转成约定 JSON（segments / 整数秒）。

支持：
    .json   契约格式，或他们当前的 timestamps 格式（小数秒）
    .srt / .vtt  转写工具常见导出格式
    .md     Markdown 表格（| 起始 | 结束 | 文本 |）或 "- 0.82s - 7.82s：文本" 行

用法：
    python scripts/voice_note_convert.py 课堂笔记.json
    python scripts/voice_note_convert.py 课堂笔记.json --title "第3讲 数据类型" --lecture-id L03
    python scripts/voice_note_convert.py demo.srt --out docs/demo.json

规则：
- 小数秒四舍五入成整数秒
- 相邻不足 3 秒的碎段向后合并（引用才有意义），超过 30 秒的段只提示、不强行切
- AI 摘要 / 关键词 / 总结等字段丢弃，只保留时间戳文本
"""

import argparse
import json
import re
from pathlib import Path

SRT_TIME = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
MD_ROW = re.compile(r"^\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|\s*(.+?)\s*\|\s*$")
MD_LINE = re.compile(r"^\s*[-*]?\s*([\d.]+)\s*s?\s*[-–—－]\s*([\d.]+)\s*s?\s*[：:]\s*(.+)$")


def _sec(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def _from_json(data: dict) -> tuple[str, list[dict]]:
    segs = data.get("segments") or data.get("timestamps") or []
    return str(data.get("title") or ""), [
        {"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"]).strip()}
        for s in segs if str(s.get("text") or "").strip()
    ]


def _from_srt(text: str) -> tuple[str, list[dict]]:
    segs = []
    for m in SRT_TIME.finditer(text):
        start = _sec(*m.groups()[:4])
        end = _sec(*m.groups()[4:])
        rest = text[m.end():].lstrip("\r\n")
        lines = []
        for line in rest.splitlines():
            if not line.strip():
                break
            if SRT_TIME.search(line) or line.strip().isdigit():
                break
            lines.append(line.strip())
        body = " ".join(lines).strip()
        if body and end > start:
            segs.append({"start": start, "end": end, "text": body})
    return "", segs


def _from_md(text: str) -> tuple[str, list[dict]]:
    segs = []
    for line in text.splitlines():
        m = MD_ROW.match(line) or MD_LINE.match(line)
        if not m:
            continue
        start, end, body = float(m.group(1)), float(m.group(2)), m.group(3).strip()
        if body and end > start:
            segs.append({"start": start, "end": end, "text": body})
    return "", segs


def merge_short(segs: list[dict], min_dur: float = 3.0) -> list[dict]:
    """把不足 min_dur 的段并向下一段；末尾的短段并回上一段。"""
    merged: list[dict] = []
    for seg in segs:
        if merged and merged[-1]["end"] - merged[-1]["start"] < min_dur:
            merged[-1]["end"] = seg["end"]
            merged[-1]["text"] += " " + seg["text"]
        else:
            merged.append(dict(seg))
    if len(merged) >= 2 and merged[-1]["end"] - merged[-1]["start"] < min_dur:
        merged[-2]["end"] = merged[-1]["end"]
        merged[-2]["text"] += " " + merged[-1]["text"]
        merged.pop()
    return merged


def convert(path: Path, title: str | None, lecture_id: str | None) -> dict:
    suffix = path.suffix.lower()
    body = path.read_text(encoding="utf-8")
    if suffix == ".json":
        detected_title, segs = _from_json(json.loads(body))
    elif suffix in (".srt", ".vtt"):
        detected_title, segs = _from_srt(body)
    elif suffix in (".md", ".markdown"):
        detected_title, segs = _from_md(body)
    else:
        raise SystemExit(f"不支持的格式：{suffix}，请用 .json / .srt / .vtt / .md")

    if not segs:
        raise SystemExit("没有解析到任何带时间戳的段落，检查文件格式")
    segs = merge_short(segs)
    long_segs = [s for s in segs if s["end"] - s["start"] > 30]
    if long_segs:
        print(f"提示：有 {len(long_segs)} 段超过 30 秒，引用会偏粗，建议上游再切细")

    return {
        "lecture_id": lecture_id or path.stem.split("_")[0],
        "title": title or detected_title or path.stem,
        "segments": [
            {"start": int(round(s["start"])), "end": int(round(s["end"])), "text": s["text"]}
            for s in segs
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="待转换的 .json / .srt / .vtt / .md")
    ap.add_argument("--title", help="讲次标题，缺省用文件里的 title 或文件名")
    ap.add_argument("--lecture-id", help="讲次编号，如 L03")
    ap.add_argument("--out", help="输出路径，默认同目录 *.converted.json")
    args = ap.parse_args()

    src = Path(args.src)
    data = convert(src, args.title, args.lecture_id)
    out = Path(args.out) if args.out else src.with_suffix(".converted.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    total = data["segments"][-1]["end"] - data["segments"][0]["start"]
    print(f"已转换：{out}")
    print(f"  title={data['title']}  segments={len(data['segments'])}  时长={total}s")


if __name__ == "__main__":
    main()
