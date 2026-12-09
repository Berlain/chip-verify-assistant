"""Optional, off-by-default client for a *locally* deployed qwen4-35b-A3B.

This module is not imported by the MCP server or the default smoke test.
Phase 1 does not invoke a model. If a later step needs to send packed
context to Qwen from this repo, call `complete()` explicitly after pointing
QWEN_BASE_URL at a local OpenAI-compatible endpoint (no cloud APIs).

The offline acceptance target is qwen4-35b-A3B. Its official 1M context does
not change the locked 32K default or 64K cap. Earlier qwen3.8-27b results are
historical only.

Example (not used automatically)::

    QWEN_BASE_URL=http://127.0.0.1:8000/v1
    QWEN_MODEL=qwen4-35b-A3B
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


class QwenConfigError(RuntimeError):
    pass


def complete(prompt: str, *, system: str = "", max_tokens: int = 8000) -> str:
    """POST chat completions to a local Qwen endpoint. Never used by default."""
    base = os.environ.get("QWEN_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("QWEN_MODEL", "qwen4-35b-A3B").strip()
    if not base:
        raise QwenConfigError(
            "QWEN_BASE_URL is unset. Point it at a local qwen4-35b-A3B OpenAI-compatible "
            "server, e.g. http://127.0.0.1:8000/v1. Cloud model endpoints are not allowed."
        )
    lowered = base.lower()
    blocked = ("openai.com", "anthropic.com", "api.deepseek.com", "openrouter.ai")
    if any(host in lowered for host in blocked):
        raise QwenConfigError(f"Refusing non-local / cloud endpoint: {base}")
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    body = json.dumps(
        {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise QwenConfigError(f"local Qwen request failed: {exc}") from exc
    return payload["choices"][0]["message"]["content"]
