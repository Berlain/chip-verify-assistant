#!/usr/bin/env python3
"""DashScope networked eval of three packed OpenTitan I2C acceptance tasks.

Never prints, logs, or writes API key material. Request dumps omit Authorization.
This is a networked DashScope eval, not offline/local-Qwen acceptance.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
FIRST_MODEL = "qwen3.8-27b"


def acceptance_pack_dir() -> Path:
    """Directory of the stretch/scl/nack acceptance packs.

    Defaults to the parent of this file (``notes/acceptance-packs``).
    Set VERIF_ACCEPTANCE_PACK_DIR to override; absolute paths are used as
    given, and relative paths are resolved from the current working directory.
    VERIF_PACK_DIR is the MCP pack-export directory and is not read here.
    """
    override = os.environ.get("VERIF_ACCEPTANCE_PACK_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


PACK_DIR = acceptance_pack_dir()
OUT_DIR = PACK_DIR / "dashscope-eval"
TIMEOUT_S = 600
MAX_TOKENS = 8000
TEMPERATURE = 0
MAX_TRANSIENT_RETRIES = 2  # total attempts = 1 + retries

SHANGHAI = timezone(timedelta(hours=8))

TASKS = [
    {
        "id": "task1-stretch",
        "query": "target clock stretching",
        "pack": "stretch",
        "title": "任务 1：Target clock stretching（查规格为主，同时定位代码并给出下一步建议）",
        "question": (
            "请仅根据下方打包的检索上下文和验证记忆，回答关于 OpenTitan I2C "
            "“target clock stretching”（目标时钟拉伸）的三个部分：\n"
            "1. 查规格：目标在何时、如何拉伸 SCL？软件可见行为、相关 CSR / 中断是什么？\n"
            "2. 定位代码：指出相关 RTL（目标 FSM、控制器如何检测拉伸）和 testbench / sequence。\n"
            "3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。\n"
            "引用必须使用包内已有的 path:start-end 引用。包里没有的内容请写入 Gaps，不要编造。"
        ),
    },
    {
        "id": "task2-scl",
        "query": "cio_scl_i controller FSM",
        "pack": "scl",
        "title": "任务 2：Controller FSM 与 cio_scl_i（定位代码为主，同时查规格并给出下一步建议）",
        "question": (
            "请仅根据下方打包的检索上下文和验证记忆，回答关于 OpenTitan I2C "
            "控制器 FSM 如何驱动 / 采样 `cio_scl_i` 的三个部分：\n"
            "1. 查规格：SCL 的开漏连接、生成与采样约束、拉伸检测相关规定。\n"
            "2. 定位代码：`cio_scl_i` 如何连到控制器 FSM，FSM 如何驱动/采样 SCL、如何检测目标拉伸。\n"
            "3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。\n"
            "引用必须使用包内已有的 path:start-end 引用。包里没有的内容请写入 Gaps，不要编造。"
        ),
    },
    {
        "id": "task3-nack",
        "query": "controller NACK handling",
        "pack": "nack",
        "title": "任务 3：Controller NACK handling（下一步建议为主，同时查规格并定位代码）",
        "question": (
            "请仅根据下方打包的检索上下文和验证记忆，回答关于 OpenTitan I2C "
            "“Controller NACK handling”（控制器侧收到 unexpected NACK）的三个部分：\n"
            "1. 查规格：halt 语义、相关 CSR / 中断、软件恢复路径、超时自动 STOP。\n"
            "2. 定位代码：相关控制器 FSM、CSR，以及 host/controller 侧 testbench / sequence。"
            "须与 target NACK（目标主动 NACK）路径区分开。\n"
            "3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。\n"
            "引用必须使用包内已有的 path:start-end 引用。包里没有的内容请写入 Gaps，不要编造。"
            "验证记忆若全是 clock-stretch fixture、没有专门的 controller-NACK 结论，请如实指出，不要把 stretch 日志当成 NACK 失败单。"
        ),
    },
]

SYSTEM_INSTRUCTIONS = """你是芯片验证助手，不是闭环代理。只根据用户消息里提供的打包检索上下文（retrieved）和验证记忆（memory）作答。

对每个问题必须写出三个小节：
1. 查规格
2. 定位代码（相关 RTL / testbench）
3. 下一步建议（可执行的验证步骤）

硬性规则：
- 每一条事实都要带打包材料中的引用，格式为路径加行号（path:start-end），与包内 citation 一致。
- 只能使用打包材料中的事实。不要引入未引用的外部知识，不要补写包外源码或文档。
- 包内没有的内容写在 “Gaps” 小节，明确说未进入本包。
- 不要编写完整 testbench，不要声称已跑回归，不要自动修 bug。
- 验证记忆中标注为 sample fixture / SAMPLE FIXTURE 的失败用例和日志只是样例模板，不是真实回归结果，不得当作已确认的硅前失败。
- 说明（instructions）桶仅包含本段系统说明；不要假设还有未给出的公司规范。
- 用中文作答，引用路径保持原文。
""".strip()


def shanghai_now() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def load_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise SystemExit("DASHSCOPE_API_KEY is unset")
    return key


def api_request(method: str, url: str, key: str, body: dict | None, timeout: int) -> tuple[int, dict | str]:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    }
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload
    except urllib.error.URLError as exc:
        # Do not include request headers; reason only.
        raise ConnectionError(f"network error: {type(exc).__name__}: {exc.reason}") from exc


def is_auth_failure(status: int, payload: dict | str) -> bool:
    if status in (401, 403):
        return True
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    lowered = text.lower()
    needles = ("unauthorized", "invalid api key", "invalid_api_key", "authentication", "access denied")
    return any(n in lowered for n in needles) and status in (400, 401, 403, 404)


def is_model_rejected(status: int, payload: dict | str) -> bool:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    lowered = text.lower()
    model_needles = (
        "model not exist",
        "model_not_found",
        "unknown model",
        "does not exist",
        "invalid model",
        "model name is invalid",
        "arrearage",
        "not found",
        "unsupported model",
        "no such model",
        "unavailable",
    )
    if status in (400, 404, 422) and any(n in lowered for n in model_needles):
        return True
    if status == 404:
        return True
    return False


def is_transient(status: int, exc: Exception | None) -> bool:
    if exc is not None:
        return True
    return status in (408, 409, 425, 429, 500, 502, 503, 504)


def list_models(key: str) -> list[str]:
    status, payload = api_request("GET", f"{BASE_URL}/models", key, None, 60)
    out = {
        "saved_at": shanghai_now(),
        "http_status": status,
        "response": payload,
    }
    (OUT_DIR / "models-list.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    ids: list[str] = []
    if isinstance(payload, dict):
        data = payload.get("data") or payload.get("models") or []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    ids.append(str(item["id"]))
                elif isinstance(item, str):
                    ids.append(item)
    return ids


def pick_closest_qwen38_27b(ids: list[str]) -> str | None:
    """Pick the closest official Qwen 3.8 27B-class chat id from the API list."""
    if not ids:
        return None
    lower_map = {i.lower(): i for i in ids}

    def score(mid: str) -> tuple:
        m = mid.lower()
        # Higher is better. Prefer chat/instruct over base, 27b-class, 3.8 family.
        s = 0
        if "qwen" not in m:
            return (-1000, m)
        if any(x in m for x in ("embed", "rerank", "tts", "whisper", "vl", "audio", "omni", "image", "asr")):
            s -= 50
        if "3.8" in m or "3-8" == m[m.find("qwen")+4:m.find("qwen")+7]:
            s += 30
        if "qwen3.8" in m or "qwen-3.8" in m or "qwen3-8" in m:
            s += 20
        if "27b" in m or "27-b" in m:
            s += 25
        if any(x in m for x in ("28b", "30b", "32b", "14b", "22b")):
            s += 8  # nearby size, weaker than 27b
        if any(x in m for x in ("instruct", "chat", "plus")):
            s += 10
        if "base" in m:
            s -= 8
        if "coder" in m:
            s -= 2
        return (s, -len(m), m)

    ranked = sorted(ids, key=score, reverse=True)
    best = ranked[0]
    if score(best)[0] <= 0:
        # fallback: any qwen with 27b
        for mid in ids:
            ml = mid.lower()
            if "qwen" in ml and "27b" in ml:
                return mid
        return None
    return best


def build_user_prompt(task: dict) -> str:
    retrieved = (PACK_DIR / f"{task['pack']}-retrieved.txt").read_text(encoding="utf-8")
    memory = (PACK_DIR / f"{task['pack']}-memory.txt").read_text(encoding="utf-8")
    return (
        f"{task['title']}\n"
        f"打包查询（query）：{task['query']}\n\n"
        f"{task['question']}\n\n"
        "======= PACKED RETRIEVED CONTEXT =======\n"
        f"{retrieved}\n\n"
        "======= PACKED VERIFICATION MEMORY =======\n"
        f"{memory}\n"
    )


def call_chat(key: str, model: str, messages: list[dict], timeout: int) -> tuple[int, dict | str, int]:
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": MAX_TOKENS,
        "temperature": TEMPERATURE,
    }
    attempts = 1 + MAX_TRANSIENT_RETRIES
    last_status = 0
    last_payload: dict | str = {}
    for attempt in range(1, attempts + 1):
        t0 = time.time()
        try:
            status, payload = api_request(
                "POST", f"{BASE_URL}/chat/completions", key, body, timeout
            )
        except ConnectionError as exc:
            elapsed = int(time.time() - t0)
            err = {"error": str(exc), "elapsed_s": elapsed, "attempt": attempt}
            if attempt < attempts:
                time.sleep(5 * attempt)
                last_status, last_payload = 0, err
                continue
            return 0, err, elapsed
        elapsed = int(time.time() - t0)
        last_status, last_payload = status, payload
        if 200 <= status < 300:
            return status, payload, elapsed
        if is_auth_failure(status, payload):
            return status, payload, elapsed
        if is_model_rejected(status, payload):
            return status, payload, elapsed
        if is_transient(status, None) and attempt < attempts:
            time.sleep(5 * attempt)
            continue
        return status, payload, elapsed
    return last_status, last_payload, 0


def extract_text(payload: dict | str) -> str:
    if not isinstance(payload, dict):
        return str(payload)
    choices = payload.get("choices") or []
    if not choices:
        return ""
    msg = (choices[0] or {}).get("message") or {}
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or ""
    if content and reasoning:
        return f"<reasoning>\n{reasoning}\n</reasoning>\n\n{content}"
    return content or reasoning


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    key = load_key()
    run_meta = {
        "kind": "DashScope networked eval (not offline/local-Qwen acceptance)",
        "started_at": shanghai_now(),
        "timezone": "Asia/Shanghai (UTC+8)",
        "base_url": BASE_URL,
        "requested_model": FIRST_MODEL,
        "model_used": None,
        "first_model_error": None,
        "max_tokens": MAX_TOKENS,
        "temperature": TEMPERATURE,
        "timeout_s": TIMEOUT_S,
        "tasks": [],
    }

    model = FIRST_MODEL
    first_resolution_done = False

    for task in TASKS:
        user_prompt = build_user_prompt(task)
        messages = [
            {"role": "system", "content": SYSTEM_INSTRUCTIONS},
            {"role": "user", "content": user_prompt},
        ]
        request_obj = {
            "model": model,
            "messages": messages,
            "max_tokens": MAX_TOKENS,
            "temperature": TEMPERATURE,
        }
        req_path = OUT_DIR / f"{task['id']}-request.json"
        # Save request without auth. The user prompt is large; keep it complete.
        req_path.write_text(json.dumps(request_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Also save a compact header-only sidecar (no messages body) for quick review
        header = {
            "task_id": task["id"],
            "title": task["title"],
            "query": task["query"],
            "pack": task["pack"],
            "model": model,
            "max_tokens": MAX_TOKENS,
            "temperature": TEMPERATURE,
            "system_chars": len(SYSTEM_INSTRUCTIONS),
            "user_chars": len(user_prompt),
            "saved_at": shanghai_now(),
            "auth": "omitted",
        }
        (OUT_DIR / f"{task['id']}-request-meta.json").write_text(
            json.dumps(header, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        print(f"[{shanghai_now()}] calling model={model} task={task['id']} user_chars={len(user_prompt)}", flush=True)
        status, payload, elapsed = call_chat(key, model, messages, TIMEOUT_S)

        if (not first_resolution_done) and not (200 <= status < 300) and is_model_rejected(status, payload):
            err_text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            run_meta["first_model_error"] = {
                "requested_model": FIRST_MODEL,
                "http_status": status,
                "error": payload,
            }
            print(f"[{shanghai_now()}] first model id rejected: status={status}", flush=True)
            # persist the failed first attempt
            fail_record = {
                "saved_at": shanghai_now(),
                "task_id": task["id"],
                "requested_model": FIRST_MODEL,
                "model_used": FIRST_MODEL,
                "http_status": status,
                "elapsed_s": elapsed,
                "response": payload,
            }
            (OUT_DIR / f"{task['id']}-response-first-model-failure.json").write_text(
                json.dumps(fail_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            ids = list_models(key)
            chosen = pick_closest_qwen38_27b(ids)
            run_meta["available_models"] = ids
            run_meta["fallback_model"] = chosen
            if not chosen:
                print("No suitable fallback model id found in API list.", flush=True)
                (OUT_DIR / f"{task['id']}-response.json").write_text(
                    json.dumps(fail_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                (OUT_DIR / f"{task['id']}-answer.md").write_text("", encoding="utf-8")
                run_meta["tasks"].append({**header, "http_status": status, "elapsed_s": elapsed, "ok": False})
                first_resolution_done = True
                continue
            model = chosen
            print(f"[{shanghai_now()}] retrying with fallback model={model}", flush=True)
            # rewrite request with the model actually used for the successful/attempted call
            request_obj["model"] = model
            req_path.write_text(json.dumps(request_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            header["model"] = model
            header["requested_model_first"] = FIRST_MODEL
            (OUT_DIR / f"{task['id']}-request-meta.json").write_text(
                json.dumps(header, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            status, payload, elapsed = call_chat(key, model, messages, TIMEOUT_S)

        first_resolution_done = True
        run_meta["model_used"] = model

        usage = payload.get("usage") if isinstance(payload, dict) else None
        reply_model = payload.get("model") if isinstance(payload, dict) else None
        answer = extract_text(payload) if 200 <= status < 300 else ""
        record = {
            "saved_at": shanghai_now(),
            "task_id": task["id"],
            "query": task["query"],
            "requested_model": FIRST_MODEL,
            "model_used": model,
            "response_model_field": reply_model,
            "http_status": status,
            "elapsed_s": elapsed,
            "usage": usage,
            "response": payload,
        }
        (OUT_DIR / f"{task['id']}-response.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (OUT_DIR / f"{task['id']}-answer.md").write_text(answer, encoding="utf-8")
        task_meta = {
            **header,
            "model": model,
            "response_model_field": reply_model,
            "http_status": status,
            "elapsed_s": elapsed,
            "usage": usage,
            "ok": 200 <= status < 300 and bool(answer),
            "answer_chars": len(answer),
        }
        run_meta["tasks"].append(task_meta)
        print(
            f"[{shanghai_now()}] done task={task['id']} status={status} elapsed_s={elapsed} "
            f"answer_chars={len(answer)} usage={usage}",
            flush=True,
        )

    run_meta["finished_at"] = shanghai_now()
    (OUT_DIR / "run-summary.json").write_text(
        json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    ok = all(t.get("ok") for t in run_meta["tasks"]) and len(run_meta["tasks"]) == 3
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
