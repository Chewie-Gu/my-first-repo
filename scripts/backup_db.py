"""备份数据库：SQLite 在线备份到 data/backup/，不锁库、不停服。

运行：
    python scripts/backup_db.py
    python scripts/backup_db.py --keep 10     # 只保留最近 10 份

演示前、清库前各跑一次；备份文件带时间戳，不会互相覆盖。
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from backend.config import db_path  # noqa: E402

BACKUP_DIR = ROOT / "data" / "backup"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, default=10, help="保留最近几份，默认 10")
    args = ap.parse_args()

    src = Path(db_path())
    if not src.exists():
        print(f"数据库不存在：{src}")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_DIR / f"{src.stem}-{stamp}.db"

    with sqlite3.connect(str(src)) as source, sqlite3.connect(str(dest)) as target:
        source.backup(target)   # SQLite 官方在线备份，读写同时进行也安全

    backups = sorted(BACKUP_DIR.glob(f"{src.stem}-*.db"))
    for old in backups[:-args.keep]:
        old.unlink()
    print(f"已备份：{dest}（{dest.stat().st_size / 1024:.0f} KB），当前保留 {len(backups[-args.keep:])} 份")


if __name__ == "__main__":
    main()
