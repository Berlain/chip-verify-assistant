"""Named persistent ACP sessions plus JSONL turn/telemetry logs.

State lives under tools/opencode-acp-persistent/state/ (gitignored).
Telemetry records counts and flags only in telemetry.jsonl; turn
logs keep the prompt and assembled agent text locally.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

USAGE_KEYS = (
    "inputTokens",
    "outputTokens",
    "totalTokens",
    "cachedReadTokens",
    "cachedWriteTokens",
    "thoughtTokens",
)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def normalize_usage(usage: Mapping[str, Any] | None) -> dict[str, int | None]:
    usage = usage or {}
    out: dict[str, int | None] = {}
    for key in USAGE_KEYS:
        value = usage.get(key)
        out[key] = None if value is None else int(value)
    if out["totalTokens"] is None:
        inp = out["inputTokens"] or 0
        outp = out["outputTokens"] or 0
        if out["inputTokens"] is not None or out["outputTokens"] is not None:
            out["totalTokens"] = inp + outp
    return out


class SessionStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.root / "sessions.json"
        self.turns_path = self.root / "turns.jsonl"
        self.telemetry_path = self.root / "telemetry.jsonl"
        self.events_path = self.root / "events.jsonl"

    def _read_registry(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return {}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"corrupt session registry: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("corrupt session registry: expected object")
        return data

    def _write_registry(self, data: Mapping[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp = tempfile.mkstemp(prefix="sessions.", suffix=".json",
                                   dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, self.registry_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def list_sessions(self) -> dict[str, Any]:
        return self._read_registry()

    def get(self, name: str) -> dict[str, Any] | None:
        return self._read_registry().get(name)

    def put(self, name: str, record: Mapping[str, Any]) -> dict[str, Any]:
        if not name or not str(name).strip():
            raise ValueError("session name is required")
        data = self._read_registry()
        stored = dict(record)
        stored["name"] = name
        stored["updatedAt"] = utc_now()
        stored.setdefault("createdAt", stored["updatedAt"])
        data[name] = stored
        self._write_registry(data)
        return stored

    def append_jsonl(self, path: Path, row: Mapping[str, Any]) -> None:
        line = json.dumps(row, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def log_turn(self, row: Mapping[str, Any]) -> None:
        payload = dict(row)
        payload.setdefault("ts", utc_now())
        self.append_jsonl(self.turns_path, payload)

    def log_telemetry(self, row: Mapping[str, Any]) -> None:
        payload = dict(row)
        payload.setdefault("ts", utc_now())
        if "usage" in payload:
            payload["usage"] = normalize_usage(payload.get("usage"))
        self.append_jsonl(self.telemetry_path, payload)

    def log_event(self, row: Mapping[str, Any]) -> None:
        payload = dict(row)
        payload.setdefault("ts", utc_now())
        self.append_jsonl(self.events_path, payload)
