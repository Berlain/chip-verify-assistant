"""Optional DashScope client for networked prototypes only.

The API key is read from process.env.DASHSCOPE_API_KEY and is never printed,
logged, or written to a file. Request headers (which carry the key) are never
logged in full. Tests and offline flows must use the deterministic path and
must not require this module to succeed.

The default stand-in model is qwen3.8-27b (overridable by DASHSCOPE_MODEL).
That id is the frozen historical cloud stand-in that was actually called.
It is not the offline acceptance target. Phase-1 offline acceptance targets
a locally deployed qwen4-35b-A3B; these DashScope results must not be carried
over. The official 1M context of that local model does not change the locked
32K default or 64K cap.
"""

from __future__ import annotations

import json
import os
import re
import http.client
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
    max_tokens: int | None = 2048,
    retries: int = 1,
) -> ChatResult:
    """Call DashScope-compatible chat completions. Never logs the key or headers."""
    key = _key()
    requested = resolve_model(model)
    url = url or DEFAULT_URL
    body_obj: dict[str, Any] = {
        "model": requested,
        "messages": messages,
        "temperature": 0.1,
    }
    if max_tokens is not None:
        body_obj["max_tokens"] = max_tokens
    payload = json.dumps(body_obj).encode("utf-8")

    last_err = "DashScope request failed"
    attempts = max(1, retries + 1)
    for attempt in range(1, attempts + 1):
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
            break
        except urllib.error.HTTPError as exc:
            err = redact(exc.read().decode("utf-8", errors="replace")[:800])
            raise LLMError(f"DashScope HTTP {exc.code}: {err}") from None
        except urllib.error.URLError as exc:
            last_err = f"DashScope request failed: {redact(str(exc.reason))}"
        except TimeoutError:
            last_err = f"DashScope request timed out after {timeout}s"
        except (http.client.RemoteDisconnected, http.client.IncompleteRead, OSError) as exc:
            last_err = f"DashScope request failed: {type(exc).__name__}"
        else:
            last_err = "DashScope request failed"
        if attempt >= attempts:
            raise LLMError(last_err)
    else:
        raise LLMError(last_err)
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
