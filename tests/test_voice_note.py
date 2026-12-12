"""语音笔记导入：契约字段、timestamps 兼容、块合并与时间戳。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from backend.importer import VoiceNoteError, parse_voice_note  # noqa: E402
from voice_note_convert import convert  # noqa: E402


def write(tmp: Path, data: dict) -> Path:
    path = tmp / "note.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


class TestVoiceNote(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="voice_"))

    def test_contract_segments(self):
        data = {
            "lecture_id": "L03",
            "title": "第3讲 数据类型",
            "segments": [{"start": 0, "end": 12, "text": "第一段" * 60},
                         {"start": 12, "end": 30, "text": "第二段" * 60}],
        }
        pages = parse_voice_note(write(self.tmp, data))
        self.assertEqual(pages[0]["course"], "第3讲 数据类型")
        self.assertEqual(pages[0]["source_type"], "audio")
        self.assertEqual(pages[0]["start_ms"], 0)
        self.assertGreaterEqual(len(pages), 1)

    def test_timestamps_alias_and_float_seconds(self):
        """语音笔记组现在导出的字段叫 timestamps、秒数是小数，必须能直接吃。"""
        data = {
            "title": "计算机编程语言学习笔记",
            "summary": "这段是 AI 摘要，不应入库",
            "timestamps": [{"start": 0.37, "end": 3.51, "text": "变量是什么" * 40},
                           {"start": 3.51, "end": 6.2, "text": "常量是什么" * 40}],
        }
        pages = parse_voice_note(write(self.tmp, data))
        self.assertEqual(pages[0]["source_type"], "audio")
        self.assertEqual(pages[0]["start_ms"], 370)
        self.assertNotIn("AI 摘要", pages[0]["text"])

    def test_string_time_rejected(self):
        data = {"title": "L03", "segments": [{"start": "00:12", "end": 20, "text": "x"}]}
        with self.assertRaises(VoiceNoteError):
            parse_voice_note(write(self.tmp, data))

    def test_empty_segments_rejected(self):
        with self.assertRaises(VoiceNoteError):
            parse_voice_note(write(self.tmp, {"title": "L03", "segments": []}))


class TestConverter(unittest.TestCase):
    """上游给 SRT / Markdown 也能转成契约 JSON。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="convert_"))

    def test_srt_to_contract(self):
        srt = """1
00:00:00,500 --> 00:00:01,500
变量是什么

2
00:00:01,500 --> 00:00:06,000
变量是程序运行中可以改变的量
"""
        src = self.tmp / "L03.srt"
        src.write_text(srt, encoding="utf-8")
        data = convert(src, "第3讲 数据类型", "L03")
        self.assertEqual(data["lecture_id"], "L03")
        self.assertEqual(data["title"], "第3讲 数据类型")
        # 0.5–1.5 秒的碎段被合并到下一段
        self.assertEqual(len(data["segments"]), 1)
        self.assertEqual(data["segments"][0]["start"], 0)
        self.assertEqual(data["segments"][0]["end"], 6)
        self.assertIsInstance(data["segments"][0]["start"], int)

    def test_markdown_timestamp_lines(self):
        md = """# 笔记
- 0.82s - 7.82s：我们来算一下
- 7.82s - 14.82s：这是第二句
"""
        src = self.tmp / "note.md"
        src.write_text(md, encoding="utf-8")
        data = convert(src, None, None)
        self.assertEqual(len(data["segments"]), 2)
        self.assertEqual(data["segments"][0]["start"], 1)
        self.assertEqual(data["segments"][1]["start"], 8)


if __name__ == "__main__":
    unittest.main()
