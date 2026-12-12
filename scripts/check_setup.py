"""一键自检：确认本地环境是否能正常跑（含 LLM 与语音笔记 JSON 兼容性）。

用法：
    python scripts/check_setup.py

只读检查，不修改任何文件与数据库。
"""

import socket
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from backend import config, db  # noqa: E402

problems: list[str] = []
notes: list[str] = []


def line(name: str, ok: bool, detail: str, fix: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
    if not ok:
        problems.append(fix or f"{name}：{detail}")


def main() -> int:
    env_file = ROOT / ".env"
    line("仓库根目录 .env", env_file.exists(), str(env_file),
         "在仓库根目录执行 Copy-Item .env.example .env，再填入 Key（Key 私下索取，勿发群）")

    line("LLM 已配置", config.llm_ready(),
         f"model={config.LLM_MODEL} base={config.LLM_API_BASE}",
         "检查 .env 里 LLM_API_KEY 是否为空或仍含「在这里填」，改完重启后端")

    importer_src = (ROOT / "src" / "backend" / "importer.py").read_text(encoding="utf-8")
    line("语音 JSON 兼容 timestamps", "timestamps" in importer_src,
         "importer.py 已支持 segments / timestamps",
         "代码是旧版本：git checkout main; git pull，然后重启后端")

    if not db.db_path().exists():
        line("数据库文件", False, str(db.db_path()),
             "python scripts/init_db.py --reset --index testPPT")
        chunks = -1
    else:
        conn = sqlite3.connect(db.db_path())
        try:
            chunks = conn.execute("SELECT COUNT(*) FROM chunk").fetchone()[0]
        finally:
            conn.close()
        line("数据库可读", True, f"{db.db_path()}  schema={db.SCHEMA_VERSION}  chunks={chunks}")
        if chunks != 264:
            notes.append(f"当前 {chunks} 块，标准语料为 264 块；若做过额外导入，"
                         "评测前执行 python scripts/init_db.py --reset --index testPPT")

    with socket.socket() as s:
        busy = s.connect_ex(("127.0.0.1", 8000)) == 0
    line("端口 8000", not busy, "已被后端占用" if busy else "空闲",
         "端口被占用：先停掉旧后端再启动，避免跑的是旧代码")

    print()
    if problems:
        print("需要处理：")
        for i, p in enumerate(problems, 1):
            print(f"  {i}. {p}")
    else:
        print("环境检查通过。启动：python src/backend/app.py")
    for n in notes:
        print(f"提示：{n}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
