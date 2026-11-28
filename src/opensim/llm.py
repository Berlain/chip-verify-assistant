"""Optional DashScope client for networked prototypes only.

The API key is read from process.env.DASHSCOPE_API_KEY and is never printed,
logged, or written to a file. Request headers (which carry the key) are never
logged in full. Tests and offline flows must use the deterministic path and
must not require this module to succeed.

The default stand-in model is qwen3.8-27b (overridable by DASHSCOPE_MODEL).
This is a cloud stand-in for the local small model, not offline local-qwen
acceptance.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

KEY_ENV = "DASHSCOPE_API_KEY"
MODEL_ENV = "DASHSCOPE_MODEL"
DEFAULT_MODEL = "qwen3.8-27b"
DEFAULT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
DEFAULT_TIMEOUT = 300


class LLMError(RuntimeError):
    pass


def api_key_configured() -> bool:
    key = os.environ.get(KEY_ENV)
    return bool(key and key.strip())


def resolve_model(explicit: str | None = None) -> str:
    return (explicit or os.environ.get(MODEL_ENV) or DEFAULT_MODEL).strip()


def redact(text: str | None) -> str:
    """Strip a configured API key (and Bearer headers) from text before it is stored or printed."""
    if not text:
        return ""
    out = str(text)
    key = (os.environ.get(KEY_ENV) or "").strip()
    if key:
        out = out.replace(key, "***REDACTED***")
    out = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+", r"\1***REDACTED***", out)
    return out


def _key() -> str:
    key = (os.environ.get(KEY_ENV) or "").strip()
    if not key:
        raise LLMError(f"{KEY_ENV} is not set")
    return key


@dataclass
class ChatResult:
    content: str
    requested_model: str
    model: str
    usage: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def chat(
    messages: list[dict[str, str]],
    *,
    timeout: int = DEFAULT_TIMEOUT,
    model: str | None = None,
    url: str | None = None,
) -> ChatResult:
    """Call DashScope-compatible chat completions. Never logs the key or headers."""
    key = _key()
    requested = resolve_model(model)
    url = url or DEFAULT_URL
    payload = json.dumps(
        {
            "model": requested,
            "messages": messages,
            "temperature": 0.1,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err = redact(exc.read().decode("utf-8", errors="replace")[:800])
        raise LLMError(f"DashScope HTTP {exc.code}: {err}") from None
    except urllib.error.URLError as exc:
        raise LLMError(f"DashScope request failed: {redact(str(exc.reason))}") from None
    except TimeoutError:
        raise LLMError(f"DashScope request timed out after {timeout}s") from None
    try:
        data = json.loads(body)
        content = data["choices"][0]["message"]["content"]
        used = data.get("model") or requested
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        return ChatResult(
            content=content or "",
            requested_model=requested,
            model=str(used),
            usage={k: v for k, v in usage.items() if k in {"prompt_tokens", "completion_tokens", "total_tokens"}},
        )
    except (KeyError, IndexError, json.JSONDecodeError, TypeError) as exc:
        raise LLMError("DashScope response was missing choices[0].message.content") from exc
