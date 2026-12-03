"""第 1 步：解析课件。一页一块，规则见 docs/切块方案.md。

输入：.pptx 路径
输出：[{"course": "第3章", "slide_no": 18, "title": "数组越界", "text": "..."}]

规则：
- 取「标题 + 正文 + 表格 + 备注」
- 表格每行拼成 "a | b | c"，保住列边界
- 备注拼在末尾并加前缀「备注：」
- 去空白后少于 10 个字符的页丢弃（封面、目录、纯图片页）
"""

from pathlib import Path

from pptx import Presentation

MIN_CHARS = 10


def _shape_text(slide) -> list[str]:
    parts = []
    for shape in slide.shapes:
        if shape.has_text_frame and shape.text_frame.text.strip():
            parts.append(shape.text_frame.text.strip())
        if getattr(shape, "has_table", False):
            for row in shape.table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
    return parts


def _notes_text(slide) -> str:
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    return frame.text.strip() if frame is not None else ""


def page_text(slide) -> str:
    """一页的全部可检索文本。"""
    parts = _shape_text(slide)
    notes = _notes_text(slide)
    if notes:
        parts.append("备注：" + notes)
    return "\n".join(parts)


def parse_pptx(path: str | Path) -> list[dict]:
    """解析整份课件，返回可直接入库的页列表。"""
    path = Path(path)
    pages = []
    for i, slide in enumerate(Presentation(str(path)).slides, 1):
        text = page_text(slide)
        if len(text.replace("\n", "").strip()) < MIN_CHARS:
            continue
        title = _shape_text(slide)[0].split("\n")[0][:60] if _shape_text(slide) else ""
        pages.append(
            {
                "course": path.stem,
                "slide_no": i,
                "title": title,
                "text": text,
            }
        )
    return pages


if __name__ == "__main__":
    import sys

    for p in parse_pptx(sys.argv[1])[:3]:
        print(f"[{p['course']}-{p['slide_no']}] {p['title']}")
        print(p["text"][:120].replace("\n", " / "))
