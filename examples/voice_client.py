"""外部调用示例：导入一讲转写 → 问一句 → 打印带时间戳的引用。

先转换格式：
    python scripts/voice_note_convert.py 课堂笔记.json --title "第3讲 数据类型" --lecture-id L03

再调用：
    python examples/voice_client.py 课堂笔记.converted.json --question "指针变量里存的是什么"
    python examples/voice_client.py 课堂笔记.converted.json --token demo-token
"""

import argparse
import json
import sys
from pathlib import Path

import requests


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file", help="转换后的契约 JSON")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--token", default="", help="与服务端 EXTERNAL_API_TOKEN 一致")
    ap.add_argument("--question", default="这一讲主要讲了什么")
    args = ap.parse_args()

    headers = {"Content-Type": "application/json"}
    if args.token:
        headers["X-API-Token"] = args.token

    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    imported = requests.post(f"{args.base_url}/external/import", headers=headers,
                             json=data, timeout=60)
    print("导入：", imported.status_code, imported.text[:200])
    if imported.status_code != 200:
        sys.exit(1)

    asked = requests.post(f"{args.base_url}/external/ask", headers=headers,
                          json={"question": args.question}, timeout=120)
    print("提问：", asked.status_code)
    result = asked.json()
    print("答案：", result.get("answer", "")[:300])
    for c in result.get("citations", []):
        print(f"  - {c['label']}  {c['text'][:40]}")


if __name__ == "__main__":
    main()
