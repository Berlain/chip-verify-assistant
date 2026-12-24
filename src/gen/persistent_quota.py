"""Persistent-session stage B (O-5): subagent segmented quota,
observe-only calibration.

Plan P-5/O-5: subagent budget tiers were declarations only; the
persistent sample's subagent peak (138,918) exceeded the debug
tier (128K) with no mechanism and no超限 behaviour defined, and
M4 KV-token weights estimated from tier caps may systematically
underestimate. Stage B segments the quota (system / spec /
evidence / log bucket / output reserve) and runs it observe-only
first: over-tier distribution and simulated blocked impact are
measured before any hard execution is opted into, because a
repairer reading many files may be behaving reasonably and a
hard quota could convert a budget problem into a failure rate
(review medium-7). Acceptance therefore also looks at quality
and blocked-recovery, never compliance alone.

Deterministic only. Default mode observe: recording never
raises on over-quota and never blocks work. enforce exists only
as an explicit opt-in for a later decision; stage B does not
enable it anywhere.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

MODES = ("off", "observe", "enforce")
SEGMENTS = ("system", "spec", "evidence", "log_bucket",
            "output_reserve")
# Budget tiers (existing口径): lookup 32K / locate 64K / debug
# 128K. Generation roles have no tier of their own yet; they map
# to debug for calibration until stage-B data says otherwise --
# declared here, not hidden.
TIER_TOKENS = {"lookup": 32 * 1024, "locate": 64 * 1024,
               "debug": 128 * 1024}
ROLE_TIERS = {
    "review": "locate",
    "debug": "debug",
    "generate": "debug",
    "designer": "debug",
    "tb_writer": "debug",
    "sva_writer": "debug",
    "repair": "debug",
    "repairer": "debug",
    "lookup": "lookup",
}
# Segment shares of the tier cap: calibration starting point,
# not a claim. System+tool definitions measured 12.8% of main
# content in A0; subagent segment shares are what observe-only
# recording exists to measure.
SEGMENT_SHARES = {
    "system": 0.15,
    "spec": 0.20,
    "evidence": 0.30,
    "log_bucket": 0.20,
    "output_reserve": 0.15,
}
OUTCOMES = ("completed", "quality_gate_met", "blocked",
            "timeout", "cancelled", "failed")


class QuotaError(ValueError):
    pass


class QuotaExceeded(QuotaError):
    """Raised only in explicit enforce opt-in mode."""


def _check_mode(mode):
    if mode not in MODES:
        raise QuotaError(
            f"unknown quota mode {mode!r}, expected {MODES}")
    return mode


def segment_caps(tier: str) -> dict[str, int]:
    if tier not in TIER_TOKENS:
        raise QuotaError(
            f"unknown tier {tier!r}, expected "
            f"{tuple(TIER_TOKENS)}")
    total = TIER_TOKENS[tier]
    caps = {seg: int(total * share)
            for seg, share in SEGMENT_SHARES.items()}
    # Rounding remainder goes to evidence (largest working set).
    caps["evidence"] += total - sum(caps.values())
    return caps


def _percentile(values: Sequence[int], q: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1,
              max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


class QuotaMeter:
    """Observe-only segmented quota recording + calibration
    report. Every dispatch lands in the denominator, including
    blocked/timeout/cancelled (plan section 5 discipline)."""

    def __init__(self, mode="observe"):
        self.mode = _check_mode(mode)
        self._records: list[dict] = []

    def record(self, *, role, segment_tokens, peak_tokens,
               outcome="completed", recovered_after_blocked=None,
               tier=None, experiment_id=None):
        if role not in ROLE_TIERS:
            raise QuotaError(
                f"unknown role {role!r}, expected "
                f"{tuple(ROLE_TIERS)}")
        tier = tier or ROLE_TIERS[role]
        caps = segment_caps(tier)  # validates tier
        if outcome not in OUTCOMES:
            raise QuotaError(
                f"unknown outcome {outcome!r}, expected "
                f"{OUTCOMES}")
        if not isinstance(segment_tokens, Mapping):
            raise QuotaError("segment_tokens must be an object")
        unknown = set(segment_tokens) - set(SEGMENTS)
        if unknown:
            raise QuotaError(
                f"unknown segments {sorted(unknown)}, "
                f"expected {SEGMENTS}")
        segments = {}
        for seg in SEGMENTS:
            value = segment_tokens.get(seg, 0)
            if isinstance(value, bool) or \
                    not isinstance(value, int) or value < 0:
                raise QuotaError(
                    f"segment {seg} must be a non-negative int")
            segments[seg] = value
        if isinstance(peak_tokens, bool) or \
                not isinstance(peak_tokens, int) or \
                peak_tokens < 0:
            raise QuotaError(
                "peak_tokens must be a non-negative int "
                "(single-request prompt peak, plan section 5)")
        over_segments = [seg for seg in SEGMENTS
                         if segments[seg] > caps[seg]]
        total_cap = TIER_TOKENS[tier]
        record = {
            "role": role,
            "tier": tier,
            "segments": segments,
            "segment_caps": caps,
            "peak_tokens": peak_tokens,
            "tier_cap": total_cap,
            "over_tier": peak_tokens > total_cap,
            "over_segments": over_segments,
            "would_block": bool(over_segments) or
                           peak_tokens > total_cap,
            "outcome": outcome,
            "recovered_after_blocked":
                recovered_after_blocked,
            "experiment_id": experiment_id,
            # M4 weight reconciliation: estimated weight is the
            # tier cap; ratio > 1 means systematic underestimate.
            "peak_over_estimate": round(
                peak_tokens / total_cap, 4) if total_cap else 0,
        }
        if self.mode == "off":
            return {**record, "recorded": False}
        self._records.append(record)
        if self.mode == "enforce" and record["would_block"]:
            raise QuotaExceeded(
                f"role {role} peak {peak_tokens} / segments "
                f"{over_segments} over {tier} quota "
                f"{total_cap} (enforce opt-in)")
        return {**record, "recorded": True}

    def report(self):
        records = self._records
        n = len(records)
        peaks = [r["peak_tokens"] for r in records]
        over = [r for r in records if r["over_tier"]]
        would_block = [r for r in records if r["would_block"]]
        # Simulated blocked impact: dispatches that succeeded
        # (completed / quality gate met) but would have been
        # blocked under hard quota = false-block risk.
        false_block = [r for r in would_block if r["outcome"]
                       in ("completed", "quality_gate_met")]
        blocked = [r for r in records
                   if r["outcome"] == "blocked"]
        recovered = [r for r in blocked
                     if r["recovered_after_blocked"]]
        by_role: dict[str, dict] = {}
        for r in records:
            slot = by_role.setdefault(r["role"], {
                "dispatches": 0, "over_tier": 0,
                "would_block": 0, "peaks": []})
            slot["dispatches"] += 1
            slot["over_tier"] += int(r["over_tier"])
            slot["would_block"] += int(r["would_block"])
            slot["peaks"].append(r["peak_tokens"])
        for slot in by_role.values():
            slot["peak_p50"] = _percentile(slot["peaks"], 0.5)
            slot["peak_p95"] = _percentile(slot["peaks"], 0.95)
            del slot["peaks"]
        segment_over = {seg: sum(
            1 for r in records if seg in r["over_segments"])
            for seg in SEGMENTS}
        ratios = [r["peak_over_estimate"] for r in records]
        return {
            "mode": self.mode,
            "dispatches": n,
            "peak_p50": _percentile(peaks, 0.5),
            "peak_p95": _percentile(peaks, 0.95),
            "peak_max": max(peaks, default=0),
            "over_tier_count": len(over),
            "over_tier_rate": round(len(over) / n, 4) if n else 0,
            "segment_over_counts": segment_over,
            "would_block_count": len(would_block),
            "simulated_false_block_count": len(false_block),
            "simulated_false_block_rate": (
                round(len(false_block) / n, 4) if n else 0),
            "blocked_count": len(blocked),
            "blocked_recovery_rate": (
                round(len(recovered) / len(blocked), 4)
                if blocked else None),
            "quality_gate_met_count": sum(
                1 for r in records
                if r["outcome"] == "quality_gate_met"),
            "by_role": by_role,
            "m4_weight_reconciliation": {
                "peak_over_estimate_max":
                    max(ratios, default=0),
                "peak_over_estimate_mean": (
                    round(sum(ratios) / len(ratios), 4)
                    if ratios else 0),
                "underestimate_dispatches": len(over),
            },
            "enforcement": "observe_only" if self.mode
                           != "enforce" else "enforce_opt_in",
        }
