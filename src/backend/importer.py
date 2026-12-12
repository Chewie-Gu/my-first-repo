"""语音笔记导入器：JSON → 与课件同构的页列表，交给 index.index_file 入库。

输入格式（与语音笔记组约定，见 docs/协作说明-语音笔记.md）：
    {
      "lecture_id": "L03",
      "title": "第3讲 数据类型",
      "segments": [{"start": 0, "end": 62, "text": "..."}]
    }

规则：
- 相邻 segment 合并成 200–400 字一块，块内保留原文顺序
- 一块的 start_ms 取该块第一段的 start（秒 → 毫秒）
- course 用讲次标题，slide_no 用块序号（1 起），引用时展示时间戳而不是页码
- start / end 必须是数字；传 "12:35" 这种字符串直接报错，避免入库脏数据
"""

import json
from pathlib import Path

MIN_BLOCK_CHARS = 200
MAX_BLOCK_CHARS = 400


class VoiceNoteError(ValueError):
    """语音笔记 JSON 不合约定，把原因直接告诉上传方。"""


def _seconds(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VoiceNoteError(f"{label} 必须是秒数（数字），收到的是 {value!r}；请勿使用 \"12:35\" 这类字符串")
    if value < 0:
        raise VoiceNoteError(f"{label} 不能为负数：{value}")
    return float(value)


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise VoiceNoteError("JSON 不是 UTF-8 编码，请另存为 UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise VoiceNoteError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise VoiceNoteError("顶层必须是对象（含 lecture_id / title / segments）")
    return data


def _segments(data: dict) -> list[dict]:
    # 兼容语音笔记组当前导出的 timestamps 字段（与契约里的 segments 等价，只加不改）
    raw = data.get("segments")
    if raw is None:
        raw = data.get("timestamps")
    if not isinstance(raw, list) or not raw:
        raise VoiceNoteError("segments（或 timestamps）缺失或为空，至少要有一段转写")
    segs = []
    for i, seg in enumerate(raw, 1):
        if not isinstance(seg, dict):
            raise VoiceNoteError(f"segments[{i}] 不是对象")
        text = str(seg.get("text") or "").strip()
        if not text:
            raise VoiceNoteError(f"segments[{i}] 的 text 为空")
        segs.append(
            {
                "start": _seconds(seg.get("start"), f"segments[{i}].start"),
                "end": _seconds(seg.get("end"), f"segments[{i}].end"),
                "text": text,
            }
        )
    return segs


def _merge(segments: list[dict]) -> list[dict]:
    """把细碎 segment 合并成 200–400 字的块，块内不改写原文。

    断开条件（满足其一）：累计已够 200 字；再加下一段会超过 400 字。
    早断一次能让 start_ms 更贴近内容，引用不至于全指到 00:00。
    """
    blocks = []
    cur: list[str] = []
    cur_chars = 0
    cur_start = segments[0]["start"]

    for seg in segments:
        text = seg["text"]
        if cur and (cur_chars >= MIN_BLOCK_CHARS or cur_chars + len(text) > MAX_BLOCK_CHARS):
            blocks.append({"text": "\n".join(cur), "start": cur_start})
            cur, cur_chars = [], 0
        if not cur:
            cur_start = seg["start"]
        cur.append(text)
        cur_chars += len(text)

    if cur:
        blocks.append({"text": "\n".join(cur), "start": cur_start})
    return blocks


def parse_voice_note_data(data: dict) -> list[dict]:
    """直接吃 JSON 对象（外部接口用）；字段校验与 parse_voice_note 完全一致。"""
    if not isinstance(data, dict):
        raise VoiceNoteError("顶层必须是对象（含 title / segments 或 timestamps）")

    title = str(data.get("title") or "").strip()
    if not title:
        raise VoiceNoteError("title 缺失，无法作为课程名")

    segments = _segments(data)
    blocks = _merge(segments)

    return [
        {
            "course": title,
            "slide_no": i,
            "title": title,
            "text": b["text"],
            "source_type": "audio",
            "start_ms": int(round(b["start"] * 1000)),
        }
        for i, b in enumerate(blocks, 1)
    ]


def parse_voice_note(path: str | Path) -> list[dict]:
    """解析一讲语音笔记（文件），返回与 parser.parse_any 同构的页列表。"""
    return parse_voice_note_data(_load(Path(path)))


if __name__ == "__main__":
    import sys

    for p in parse_voice_note(sys.argv[1])[:3]:
        print(f"[{p['course']}-{p['slide_no']}] start_ms={p['start_ms']} {p['text'][:80]}")
