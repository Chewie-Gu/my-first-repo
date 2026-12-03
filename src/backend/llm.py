"""调模型（OpenAI 兼容接口）。

没配 Key、网络失败、超时、返回格式不对，一律返回 None——
调用方据此走抽取式兜底，保证"没有 Key 也能演示"。
"""

import requests

from backend import config


def chat(messages: list[dict], timeout: int = 25, max_tokens: int = 400) -> str | None:
    if not config.llm_ready():
        return None
    try:
        resp = requests.post(
            f"{config.LLM_API_BASE.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {config.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": config.LLM_MODEL,
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": max_tokens,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
