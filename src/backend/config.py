"""后端配置：路径与环境变量集中在这里，其它模块不要自己读 env。"""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
UPLOAD_DIR = DATA_DIR / "upload"
INDEX_DIR = DATA_DIR / "index"


def db_path() -> Path:
    """DB_PATH 支持绝对路径和相对仓库根目录的路径。"""
    raw = os.getenv("DB_PATH", "data/index/course.db")
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


LLM_API_BASE = os.getenv("LLM_API_BASE", "https://api.deepseek.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")

# 部分网关的 qwen3 默认带「思考」，会把 max_tokens 全吃在 reasoning_content 上，
# 导致 content 为空。默认关闭；换到不支持该参数的模型时置 0。
LLM_DISABLE_THINKING = os.getenv("LLM_DISABLE_THINKING", "1").lower() not in ("0", "false", "no")

# 外部协作接口（语音笔记组）的访问令牌；不配置时只允许本机 127.0.0.1 调用
EXTERNAL_API_TOKEN = os.getenv("EXTERNAL_API_TOKEN", "")

# 默认用自写 BM25（W2 实测 17/23/29，优于 FTS5 的 15/21/28）
DEFAULT_SCORER = os.getenv("SCORER", "my_bm25")
TOP_K = int(os.getenv("TOP_K", "3"))


def llm_ready() -> bool:
    """没配 Key 或还是模板占位符时返回 False，调用方走抽取式兜底。"""
    return bool(LLM_API_KEY) and "在这里填" not in LLM_API_KEY
