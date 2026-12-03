"""建库脚本：一条命令生成 .db，可选把目录下的课件全部入库。

用法（在仓库根目录）：
    python scripts/init_db.py                      # 只建表
    python scripts/init_db.py --index testPPT      # 建表 + 入库该目录下所有 pptx
    python scripts/init_db.py --index testPPT --reset   # 先清库再入库
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from backend import config, db, index  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", help="要入库的目录（内含 .pptx）")
    ap.add_argument("--reset", action="store_true", help="先清空全部数据再入库")
    args = ap.parse_args()

    if args.reset and config.db_path().exists():
        config.db_path().unlink()

    conn = db.init_db()
    print(f"数据库：{config.db_path()}")
    print(f"schema：{db.SCHEMA_VERSION}")
    print(f"表：{', '.join(db.table_names(conn))}")

    if args.index:
        for info in index.index_dir(conn, ROOT / args.index if not Path(args.index).is_absolute() else args.index):
            print(f"  入库 {info['filename']}: {info['pages']} 页 / {info['chunks']} 块")

    s = index.stats(conn)
    print("统计：", "，".join(f"{k}={v}" for k, v in s.items()))
    conn.close()


if __name__ == "__main__":
    main()
