"""Persistent-session A0: minimal metering + token decomposition.

Deterministic, zero model cost. Parses a Claude Code main-session
transcript (JSONL) and reports, with measurement points named:

- per-request prompt tokens (input + cache_read + cache_creation
  from the usage block, deduplicated by message id): P50/P95/peak.
  Cumulative/cache-read totals are reported separately and never
  mixed into the peak (plan section 1, medium-1).
- content-size decomposition by source category (chars, and a
  chars/4 token estimate for share purposes only): system+tools
  definitions, user prompts, assistant text/thinking, tool_use
  inputs per tool, tool_result payloads per tool. Polling tools
  (Glob/ListAgents by default) are subtotalled so hypothesis H-a
  gets a recomputable share; Read results (H-b) and gate results
  (H-c) likewise. Shares are of transcript content, not of any
  single request's prompt: history re-reads multiply small items
  in cache totals, which is reported as its own number.
- dispatch audit: Agent calls, whether run_in_background was
  passed at all, and the Agent tool schema properties seen in the
  transcript's api-request-shape record (sync-dispatch gate P-2:
  if the schema has no run_in_background property, synchronous
  dispatch is not expressible and the failure is contractual).

Metric definitions follow plan section 5.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from typing import Any, Iterable, Mapping

POLLING_TOOLS = ("Glob", "ListAgents")
READ_TOOLS = ("Read",)
GATE_TOOL_SUFFIXES = ("gen_gate",)


def _chars(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    return len(json.dumps(value, ensure_ascii=False))


def _percentile(values: list[int], q: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[rank - 1]


def decompose_transcript(rows: Iterable[Mapping[str, Any]]) -> dict:
    rows = list(rows)
    id_to_tool: dict[str, str] = {}
    for row in rows:
        content = (row.get("message") or {}).get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, Mapping) \
                        and block.get("type") == "tool_use":
                    id_to_tool[block.get("id")] = \
                        block.get("name") or "?"

    prompt_tokens: list[int] = []
    usage_by_msg: dict[str, dict[str, int]] = {}
    usage_totals = Counter()
    assistant_messages = 0
    categories: Counter = Counter()
    tool_use_chars: Counter = Counter()
    tool_result_chars: Counter = Counter()
    tool_calls: Counter = Counter()
    agent_inputs: list[dict] = []
    agent_schema_props: list[str] | None = None
    agent_schema_additional: Any = None
    compaction_events = 0

    for row in rows:
        rtype = row.get("type")
        if rtype == "api-request-shape":
            shape = row.get("shape") or {}
            categories["system_chars"] = _chars(shape.get("system"))
            categories["tools_chars"] = _chars(shape.get("tools"))
            for tool in shape.get("tools") or []:
                if isinstance(tool, Mapping) \
                        and tool.get("name") in ("Agent", "Task"):
                    schema = tool.get("input_schema") or {}
                    agent_schema_props = sorted(
                        (schema.get("properties") or {}).keys())
                    agent_schema_additional = \
                        schema.get("additionalProperties")
            continue
        if rtype == "system" and "compact" in str(
                row.get("subtype") or ""):
            compaction_events += 1
        message = row.get("message") or {}
        role = message.get("role")
        usage = message.get("usage") or {}
        msg_id = message.get("id")
        if usage and rtype == "assistant":
            # One usage block repeats per content block of the same
            # message; keep the max per field (streaming snapshots
            # grow output_tokens), count the request once.
            fields = {
                "input": int(usage.get("input_tokens") or 0),
                "cache_read": int(
                    usage.get("cache_read_input_tokens") or 0),
                "cache_write": int(
                    usage.get("cache_creation_input_tokens") or 0),
                "output": int(usage.get("output_tokens") or 0),
            }
            prior = usage_by_msg.get(msg_id)
            if prior is None:
                usage_by_msg[msg_id] = fields
                assistant_messages += 1
            else:
                for key, value in fields.items():
                    prior[key] = max(prior[key], value)
        if rtype not in ("assistant", "user"):
            continue
        content = message.get("content")
        if isinstance(content, str):
            categories[f"{role or 'unknown'}_text_chars"] += \
                len(content)
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, Mapping):
                    continue
                btype = block.get("type")
                if btype == "text":
                    categories[f"{role}_text_chars"] += _chars(
                        block.get("text"))
                elif btype == "thinking":
                    categories["assistant_thinking_chars"] += \
                        _chars(block.get("thinking"))
                elif btype == "tool_use":
                    name = block.get("name") or "?"
                    tool_calls[name] += 1
                    tool_use_chars[name] += _chars(block.get("input"))
                    if name in ("Agent", "Task"):
                        agent_inputs.append(
                            dict(block.get("input") or {}))
                elif btype == "tool_result":
                    name = id_to_tool.get(
                        block.get("tool_use_id"), "?")
                    tool_result_chars[name] += _chars(
                        block.get("content"))

    for fields in usage_by_msg.values():
        prompt_tokens.append(fields["input"] + fields["cache_read"]
                             + fields["cache_write"])
        for key, value in fields.items():
            usage_totals[key] += value

    def subtotal(counter: Counter, names) -> int:
        return sum(counter.get(n, 0) for n in names)

    gate_tools = [n for n in tool_result_chars
                  if any(n.endswith(s) for s in GATE_TOOL_SUFFIXES)]
    content_total = (
        sum(categories.values()) + sum(tool_use_chars.values())
        + sum(tool_result_chars.values()))
    dispatches = len(agent_inputs)
    polling_calls = subtotal(tool_calls, POLLING_TOOLS)

    def share(chars: int) -> float:
        return round(chars / content_total, 4) if content_total \
            else 0.0

    return {
        "requests": len(prompt_tokens),
        "assistant_messages": assistant_messages,
        "prompt_tokens_per_request": {
            "p50": _percentile(prompt_tokens, 0.50),
            "p95": _percentile(prompt_tokens, 0.95),
            "peak": max(prompt_tokens, default=0),
            "measurement": "input+cache_read+cache_creation "
                           "per usage block, deduped by message id",
        },
        "usage_totals": dict(usage_totals),
        "non_cache_total": usage_totals["input"]
        + usage_totals["output"] + usage_totals["cache_write"],
        "compaction_events_observed": compaction_events,
        "content_chars_total": content_total,
        "categories_chars": dict(categories),
        "tool_calls": dict(tool_calls),
        "tool_use_input_chars": dict(tool_use_chars),
        "tool_result_chars_ranked": [
            {"tool": name, "chars": chars,
             "est_tokens_chars4": chars // 4,
             "share_of_content": share(chars)}
            for name, chars in tool_result_chars.most_common()],
        "hypothesis_shares_of_content": {
            "H-a_polling_tool_results": share(subtotal(
                tool_result_chars, POLLING_TOOLS)),
            "H-b_read_tool_results": share(subtotal(
                tool_result_chars, READ_TOOLS)),
            "H-c_gate_tool_results": share(subtotal(
                tool_result_chars, gate_tools)),
            "H-d_system_plus_tools": share(
                categories.get("system_chars", 0)
                + categories.get("tools_chars", 0)),
            "assistant_text_plus_thinking": share(
                categories.get("assistant_text_chars", 0)
                + categories.get("assistant_thinking_chars", 0)),
            "user_text": share(categories.get("user_text_chars", 0)),
        },
        "polling": {
            "polling_calls": polling_calls,
            "dispatches": dispatches,
            "polling_per_dispatch": round(
                polling_calls / dispatches, 2) if dispatches else None,
        },
        "dispatch_audit": {
            "agent_calls": dispatches,
            "run_in_background_passed": sum(
                1 for a in agent_inputs
                if "run_in_background" in a),
            "run_in_background_false": sum(
                1 for a in agent_inputs
                if a.get("run_in_background") is False),
            "agent_schema_properties": agent_schema_props,
            "agent_schema_additional_properties":
                agent_schema_additional,
            "sync_dispatch_expressible": (
                None if agent_schema_props is None
                else "run_in_background" in agent_schema_props),
        },
    }


def decompose_file(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    return decompose_transcript(rows)
