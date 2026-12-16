"""Budget usage accounting (stage 5 of docs/budget-tiers-design.md).

Observe-only: every pack appends one structured JSONL record so the team
can see the real tier mix before deciding on concurrency quotas (design
decision 3: observe first, no throttling). Accounting never changes a
pack result and never limits anything. A write failure degrades to a
warning marker in the pack summary instead of failing the pack.

Records contain counts and flags only -- never the question, retrieved
text, memory text, or log text -- so the accounting file does not become
a second copy of sensitive material.

Controls (stage 2 style, environment layer):
- VERIF_ACCOUNTING=off disables (on/1/true/yes enable; default on).
  Any other value is an error naming the variable.
- VERIF_ACCOUNTING_PATH overrides the file location. The default is
  data/accounting/pack_usage.jsonl under the repository root; data/ is
  not version-controlled (see .gitignore).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

ENV_ACCOUNTING = "VERIF_ACCOUNTING"
ENV_ACCOUNTING_PATH = "VERIF_ACCOUNTING_PATH"
_ON = {"on", "1", "true", "yes"}
_OFF = {"off", "0", "false", "no"}


class AccountingConfigError(ValueError):
    """Invalid accounting configuration; message names the variable."""


def default_accounting_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "accounting" / "pack_usage.jsonl"


def accounting_enabled(
    override: bool | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Parameter > environment > default on. Invalid env values error."""
    if override is not None:
        return override
    env = os.environ if environ is None else environ
    raw = env.get(ENV_ACCOUNTING, "").strip().lower()
    if not raw:
        return True
    if raw in _ON:
        return True
    if raw in _OFF:
        return False
    raise AccountingConfigError(
        f"{ENV_ACCOUNTING}={raw!r}: expected on/off (or 1/0, true/false)"
    )


def accounting_path(
    override: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    if override is not None:
        return Path(override)
    env = os.environ if environ is None else environ
    raw = env.get(ENV_ACCOUNTING_PATH, "").strip()
    return Path(raw) if raw else default_accounting_path()


def build_record(summary: Mapping[str, Any], entrypoint: str) -> dict[str, Any]:
    """One accounting record from a pack summary. Counts and flags only."""
    retrieved_used = int(summary.get("packed_tokens", 0))
    memory_used = int(summary.get("packed_memory_tokens", 0))
    log_used = int(summary.get("packed_log_tokens", 0))
    input_budget = int(summary.get("input_budget", 0))
    packed_total = (retrieved_used + memory_used + log_used
                    + int(summary.get("packed_instruction_tokens", 0)))
    return {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "entrypoint": entrypoint,
        "task_id": summary.get("task_id"),
        "tier": summary.get("tier"),
        "requested_tier": summary.get("requested_tier"),
        "tier_capped": bool(summary.get("tier_capped", False)),
        "budget_clamped": bool(summary.get("budget_clamped", False)),
        "input_budget": input_budget,
        "requested_input_budget": summary.get("requested_input_budget"),
        "output_reserve_tokens": summary.get("output_reserve_tokens"),
        "packed_total_tokens": packed_total,
        "utilization": round(packed_total / input_budget, 4) if input_budget else 0.0,
        "buckets": {
            "retrieved": {
                "budget": summary.get("retrieved_budget"),
                "used": retrieved_used,
                "items": summary.get("packed_items"),
                "dropped_items": summary.get("dropped"),
            },
            "memory": {
                "budget": summary.get("reserved_memory_tokens"),
                "used": memory_used,
                "items": summary.get("packed_memory_items"),
                "dropped_items": summary.get("dropped_memory"),
            },
            "instruction": {
                "budget": summary.get("reserved_instruction_tokens"),
                # Stage 6 task summary is the only packing-filled part;
                # the rest stays reserved for the harness.
                "used": int(summary.get("packed_instruction_tokens", 0)),
            },
            "log": {
                "budget": summary.get("reserved_log_tokens", 0),
                "used": log_used,
                "items": summary.get("packed_log_items", 0),
                "dropped_items": summary.get("dropped_log", 0),
                "truncated": bool(summary.get("log_truncated", False)),
            },
        },
    }


def append_record(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def record_pack(
    summary: Mapping[str, Any],
    entrypoint: str,
    *,
    enabled: bool | None = None,
    path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[bool, str | None]:
    """Append one record. Returns (recorded, warning).

    Disabled accounting is (False, None). A write failure is
    (False, warning) -- the caller surfaces the warning in the pack
    summary; the pack itself never fails because of accounting.
    Invalid configuration (bad VERIF_ACCOUNTING) still raises, matching
    the stage 2 config layer: misconfiguration is loud, I/O failure is
    degraded.
    """
    if not accounting_enabled(enabled, environ):
        return False, None
    target = accounting_path(path, environ)
    try:
        append_record(target, build_record(summary, entrypoint))
    except OSError as exc:
        return False, f"accounting write failed ({target}): {exc}"
    return True, None


def load_records(path: Path | str) -> tuple[list[dict[str, Any]], int]:
    """Read accounting JSONL. Returns (records, malformed_line_count)."""
    records: list[dict[str, Any]] = []
    malformed = 0
    p = Path(path)
    if not p.is_file():
        return records, malformed
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if isinstance(rec, dict):
            records.append(rec)
        else:
            malformed += 1
    return records, malformed


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Distribution summary for the post-observation quota decision."""
    by_tier: dict[str, dict[str, Any]] = {}
    by_day: dict[str, dict[str, int]] = defaultdict(
        lambda: {"packs": 0, "packed_total_tokens": 0})
    by_entrypoint: dict[str, int] = defaultdict(int)
    capped = clamped = log_packs = log_truncated = 0
    for rec in records:
        tier = str(rec.get("tier") or "unknown")
        total = int(rec.get("packed_total_tokens") or 0)
        bucket = by_tier.setdefault(tier, {
            "packs": 0, "packed_total_tokens": 0,
            "peak_packed_tokens": 0, "input_budget_total": 0})
        bucket["packs"] += 1
        bucket["packed_total_tokens"] += total
        bucket["peak_packed_tokens"] = max(bucket["peak_packed_tokens"], total)
        bucket["input_budget_total"] += int(rec.get("input_budget") or 0)
        day = str(rec.get("ts") or "")[:10] or "unknown"
        by_day[day]["packs"] += 1
        by_day[day]["packed_total_tokens"] += total
        by_entrypoint[str(rec.get("entrypoint") or "unknown")] += 1
        capped += bool(rec.get("tier_capped"))
        clamped += bool(rec.get("budget_clamped"))
        log_bucket = (rec.get("buckets") or {}).get("log") or {}
        if log_bucket.get("budget"):
            log_packs += 1
            log_truncated += bool(log_bucket.get("truncated"))
    total_packs = len(records)
    for bucket in by_tier.values():
        bucket["share"] = round(bucket["packs"] / total_packs, 4) if total_packs else 0.0
        bucket["mean_packed_tokens"] = (
            round(bucket["packed_total_tokens"] / bucket["packs"], 1)
            if bucket["packs"] else 0.0)
        bucket["mean_utilization"] = (
            round(bucket["packed_total_tokens"] / bucket["input_budget_total"], 4)
            if bucket["input_budget_total"] else 0.0)
    return {
        "total_packs": total_packs,
        "by_tier": dict(sorted(by_tier.items())),
        "by_entrypoint": dict(sorted(by_entrypoint.items())),
        "by_day": dict(sorted(by_day.items())),
        "tier_capped": capped,
        "budget_clamped": clamped,
        "log_bucket_packs": log_packs,
        "log_truncated": log_truncated,
        "log_truncation_rate": round(log_truncated / log_packs, 4) if log_packs else 0.0,
    }


def format_report(path: Path | str) -> str:
    records, malformed = load_records(path)
    s = summarize_records(records)
    lines = [f"accounting report: {path}",
             f"packs: {s['total_packs']}  malformed lines skipped: {malformed}"]
    if not records:
        lines.append("(no records yet; accounting is on by default, "
                     "VERIF_ACCOUNTING=off disables)")
        return "\n".join(lines)
    lines.append("by tier (share / mean packed / peak packed / mean utilization):")
    for tier, b in s["by_tier"].items():
        lines.append(
            f"  {tier}: {b['packs']} packs ({b['share']:.1%}), "
            f"total {b['packed_total_tokens']} tok, "
            f"mean {b['mean_packed_tokens']:.0f}, peak {b['peak_packed_tokens']}, "
            f"utilization {b['mean_utilization']:.1%}")
    lines.append(f"tier_capped: {s['tier_capped']}  budget_clamped: {s['budget_clamped']}")
    lines.append(
        f"log bucket packs: {s['log_bucket_packs']}  truncated: {s['log_truncated']} "
        f"({s['log_truncation_rate']:.1%})")
    lines.append("by entrypoint: " + ", ".join(
        f"{k}={v}" for k, v in s["by_entrypoint"].items()))
    lines.append("by day:")
    for day, d in s["by_day"].items():
        lines.append(f"  {day}: {d['packs']} packs, {d['packed_total_tokens']} tok")
    lines.append(
        "quota decision input (design 5.4): align this tier mix with vLLM "
        "running/waiting, KV-cache use, TTFT percentiles and prefix-cache "
        "hit rate over the same window before setting any debug concurrency cap.")
    return "\n".join(lines)
