"""调模型（OpenAI 兼容接口）。

没配 Key、网络失败、超时、返回格式不对，一律返回 None——
调用方据此走抽取式兜底，保证"没有 Key 也能演示"。

部分网关注册的 qwen3 是思考模型：默认会把 max_tokens 全花在 reasoning_content 上，
message.content 为空。这里默认发 chat_template_kwargs.enable_thinking=false，
需要思考能力时在 .env 里设 LLM_DISABLE_THINKING=0。
"""

import requests

from backend import config


def chat(messages: list[dict], timeout: int = 25, max_tokens: int = 400) -> str | None:
    if not config.llm_ready():
        return None

    payload = {
        "model": config.LLM_MODEL,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": max_tokens,
    }
    if config.LLM_DISABLE_THINKING:
        payload["chat_template_kwargs"] = {"enable_thinking": False}

    try:
        resp = requests.post(
            f"{config.LLM_API_BASE.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {config.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        message = resp.json()["choices"][0]["message"]
        text = (message.get("content") or "").strip()
        if not text:
            print(f"[llm] 返回空 content（模型={config.LLM_MODEL}，"
                  f"reasoning_tokens 已占用 max_tokens？），改用抽取式兜底")
            return None
        return text
    except Exception as exc:  # 不抛给业务层，但把状态码打到终端，便于排查 401/404
        status = getattr(getattr(exc, "response", None), "status_code", "-")
        detail = str(exc)[:160].replace("\n", " ")
        print(f"[llm] 调用失败（{type(exc).__name__} {status}）：{detail}")
        return None
