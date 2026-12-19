"""B3b strategy sketch, evidence utility and outer replan rules.

Design: docs/design-gen-b3-design.md sections 5, 6.2, 11 (B3b) and
review todos M3/M4/M12. Deterministic only, no model calls. The
harness budget caps are the sole authority (H6): a sketch may only
*request* budget, and an over-cap request is rejected, never clamped.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .loop import GATE_ORDER, LoopError, OUTER_ADMITTED, check_invariants

# --- strategy sketch schema (5.1)
SEMANTIC_RISK_FIELDS = (
    "width_signedness", "reset", "timing_latency",
    "handshake_backpressure", "storage", "overflow_underflow",
    "undefined_inputs", "parameterization",
)
SKETCH_FIELDS = frozenset({
    "representation", "semantic_risks", "evidence_plan",
    "repair_targets", "requested_budget",
})
# sketch, RTL, TB, SVA: max_steps below the real step count is invalid
GENERATION_STEPS = ("sketch", "rtl", "tb", "sva")
MAX_REPRESENTATION_CHARS = 500
MAX_RISK_ITEM_CHARS = 300
MAX_RISK_ITEMS = 8
MAX_PLAN_ITEMS = 8
# gold TB / expected trajectory / mutation points must never enter a
# sketch (5.1); matched case-insensitively on every text field
LEAKAGE_MARKERS = ("gold_tb", "gold tb", "golden tb", "expected trajectory",
                   "expected_trajectory", "mutant", "mutation point",
                   "verdict nonce", "金tb", "金 tb", "期望轨迹", "变异点")


def _check_text(value: Any, field: str, cap: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LoopError(f"strategy_sketch.{field} must be non-empty text")
    if len(value) > cap:
        raise LoopError(
            f"strategy_sketch.{field} exceeds {cap} chars (overlong)")
    low = value.lower()
    for marker in LEAKAGE_MARKERS:
        if marker in low:
            raise LoopError(
                f"strategy_sketch.{field} contains leakage marker "
                f"{marker!r}; gold TB / expected trajectory / mutation "
                "points must not enter the sketch")
    return value.strip()


def _check_text_list(value: Any, field: str, *, cap_items: int,
                     cap_chars: int) -> list[str]:
    if not isinstance(value, (list, tuple)) or not value:
        raise LoopError(f"strategy_sketch.{field} must be a non-empty list")
    if len(value) > cap_items:
        raise LoopError(
            f"strategy_sketch.{field} exceeds {cap_items} items")
    return [_check_text(v, field, cap_chars) for v in value]


def validate_strategy_sketch(
        sketch: Mapping[str, Any], *,
        budget_caps: Mapping[str, int]) -> dict[str, Any]:
    """Validate + normalize a model-submitted sketch (5.1, H6).

    Unknown fields, overlong text and leakage markers are rejected.
    requested_budget over the harness cap is rejected outright --
    never clamped and silently executed.
    """
    if not isinstance(sketch, Mapping):
        raise LoopError("strategy_sketch must be an object")
    unknown = set(sketch) - SKETCH_FIELDS
    if unknown:
        raise LoopError(
            f"strategy_sketch unknown fields: {sorted(unknown)}")
    missing = SKETCH_FIELDS - set(sketch)
    if missing:
        raise LoopError(
            f"strategy_sketch missing fields: {sorted(missing)}")
    risks_in = sketch["semantic_risks"]
    if not isinstance(risks_in, Mapping):
        raise LoopError("strategy_sketch.semantic_risks must be an object")
    unknown_risks = set(risks_in) - set(SEMANTIC_RISK_FIELDS)
    if unknown_risks:
        raise LoopError(
            f"semantic_risks unknown fields: {sorted(unknown_risks)}")
    missing_risks = set(SEMANTIC_RISK_FIELDS) - set(risks_in)
    if missing_risks:
        raise LoopError(
            f"semantic_risks missing fields: {sorted(missing_risks)}; "
            "state 'none' explicitly instead of omitting a risk")
    risks = {f: _check_text_list(risks_in[f], f"semantic_risks.{f}",
                                 cap_items=MAX_RISK_ITEMS,
                                 cap_chars=MAX_RISK_ITEM_CHARS)
             for f in SEMANTIC_RISK_FIELDS}
    budget_in = sketch["requested_budget"]
    if not isinstance(budget_in, Mapping):
        raise LoopError("strategy_sketch.requested_budget must be an object")
    if set(budget_in) != {"max_steps", "max_output_tokens_per_step"}:
        raise LoopError(
            "requested_budget must contain exactly max_steps and "
            "max_output_tokens_per_step")
    budget: dict[str, int] = {}
    for key, value in budget_in.items():
        if isinstance(value, bool) or not isinstance(value, int) \
                or value <= 0:
            raise LoopError(f"requested_budget.{key} must be a positive int")
        cap = budget_caps.get(key)
        if cap is None:
            raise LoopError(f"harness budget cap missing for {key}")
        if value > cap:
            raise LoopError(
                f"requested_budget.{key}={value} exceeds harness cap "
                f"{cap}; rejected, not clamped (H6)")
        budget[key] = value
    if budget["max_steps"] < len(GENERATION_STEPS):
        raise LoopError(
            f"requested_budget.max_steps={budget['max_steps']} below "
            f"the {len(GENERATION_STEPS)} generation steps "
            f"{GENERATION_STEPS}")
    return {
        "representation": _check_text(
            sketch["representation"], "representation",
            MAX_REPRESENTATION_CHARS),
        "semantic_risks": risks,
        "evidence_plan": _check_text_list(
            sketch["evidence_plan"], "evidence_plan",
            cap_items=MAX_PLAN_ITEMS, cap_chars=MAX_RISK_ITEM_CHARS),
        "repair_targets": _check_text_list(
            sketch["repair_targets"], "repair_targets",
            cap_items=MAX_PLAN_ITEMS, cap_chars=MAX_RISK_ITEM_CHARS),
        "requested_budget": budget,
    }


def _norm_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def sketch_diff(old: Mapping[str, Any],
                new: Mapping[str, Any]) -> dict[str, Any]:
    """Outer-replan diff (6.2/F3). requested_budget alone is not a
    strategy change; representation wording-only edits (same
    normalized text) do not count either."""
    changed = []
    if _norm_text(str(old.get("representation", ""))) != \
            _norm_text(str(new.get("representation", ""))):
        changed.append("representation")
    for field in ("semantic_risks", "evidence_plan", "repair_targets"):
        if old.get(field) != new.get(field):
            changed.append(field)
    return {"changed_fields": changed,
            "representation_changed": "representation" in changed,
            "meaningful": bool(changed)}


def validate_outer_replan(old: Mapping[str, Any], new: Mapping[str, Any],
                          *, expected_signature: str) -> dict[str, Any]:
    """A replan must change evidence acquisition, representation or
    repair target (via the sketch fields) and name the signature it
    expects to eliminate. No-diff replans are invalid (F3): the
    caller records them via record_invalid_outer, consuming the
    sole outer chance without a repair round."""
    if not expected_signature:
        raise LoopError("outer replan must name expected_signature")
    diff = sketch_diff(old, new)
    if not diff["meaningful"]:
        raise LoopError(
            "outer replan has no strategy diff (wording/budget only); "
            "invalid attempt, consumes the outer chance (F3)")
    return {**diff, "expected_signature": expected_signature}


# M12: an invalid attempt consumes the sole outer chance, so at most
# one can ever be recorded; a second is a harness bug, rejected.
MAX_INVALID_OUTER_ATTEMPTS = 1


def check_outer_attempts(gen: Mapping[str, Any]) -> None:
    check_invariants(gen)
    if gen.get("invalid_outer_attempts", 0) > MAX_INVALID_OUTER_ATTEMPTS:
        raise LoopError("invalid_outer_attempts exceeds 1 (M12)")


# --- evidence utility (5.2, M3 lexicographic v1)
# Never-drop: terminal/safety/spec evidence and the localized primary
# failure are always kept, even over the token budget (declared).
NEVER_DROP_PREFIXES = ("safety:", "spec:")
MAX_EVIDENCE_ITEMS = 8
MAX_EVIDENCE_TOKENS = 8000


def _evidence_tokens(item: Mapping[str, Any]) -> int:
    if isinstance(item.get("token_cost"), int):
        return item["token_cost"]
    return max(1, len(str(item.get("summary", ""))) // 4)


def _never_drop(item: Mapping[str, Any]) -> bool:
    cls = str(item.get("failure_class", ""))
    return bool(item.get("never_drop")) or cls.startswith(NEVER_DROP_PREFIXES)


def select_evidence(candidates: Sequence[Mapping[str, Any]], *,
                    token_budget: int = MAX_EVIDENCE_TOKENS,
                    max_items: int = MAX_EVIDENCE_ITEMS,
                    previous_signatures: Sequence[str] = (),
                    ) -> dict[str, Any]:
    """M3 v1: lexicographic, auditable, no tuned weights.

    Order: never-drop, earlier gate stage first (scan/lint before
    behavior logs), localized, novel signature, reproducible
    (non-flaky), cheaper first. Selection is bounded by items and
    tokens; never-drop items are kept even if they alone exceed the
    budget, with over_budget declared. Dropped items keep a reason.
    """
    if token_budget <= 0 or max_items <= 0:
        raise LoopError("evidence budget must be positive")
    if token_budget > MAX_EVIDENCE_TOKENS or max_items > MAX_EVIDENCE_ITEMS:
        raise LoopError(
            f"evidence request exceeds bound "
            f"({MAX_EVIDENCE_ITEMS} items / {MAX_EVIDENCE_TOKENS} tokens)")
    prev = set(previous_signatures)
    rank = {n: i for i, n in enumerate(GATE_ORDER)}

    def key(item: Mapping[str, Any]) -> tuple:
        return (
            0 if _never_drop(item) else 1,
            rank.get(str(item.get("stage")), 99),
            0 if item.get("localized") else 1,
            0 if item.get("signature") not in prev else 1,
            1 if item.get("flaky") else 0,
            _evidence_tokens(item),
        )

    ordered = sorted(candidates, key=key)
    selected: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    total = 0
    for item in ordered:
        cost = _evidence_tokens(item)
        entry = {**item, "token_cost": cost,
                 "never_drop": _never_drop(item)}
        if _never_drop(item):
            selected.append(entry)
            total += cost
        elif len(selected) >= max_items:
            dropped.append({**entry, "drop_reason": "max_items"})
        elif total + cost > token_budget:
            dropped.append({**entry, "drop_reason": "token_budget"})
        else:
            selected.append(entry)
            total += cost
    return {"selected": selected, "dropped": dropped,
            "total_tokens": total, "token_budget": token_budget,
            "over_budget": total > token_budget,
            "truncated": bool(dropped)}


# --- oscillation / no-progress (M4)
def detect_oscillation(signatures: Sequence[str]) -> dict[str, Any]:
    """A-B-A(-B) style cycles count as no progress even though no
    signature repeats consecutively. Period 2 or 3, at least one
    full repeat of the cycle tail."""
    sigs = list(signatures)
    for period in (2, 3):
        if len(sigs) >= period + 1:
            tail = sigs[-(period + 1):]
            if len(set(tail[:period])) == period \
                    and tail[-1] == tail[0]:
                return {"oscillating": True, "period": period,
                        "cycle": tail[:period]}
    return {"oscillating": False, "period": None, "cycle": []}


def no_progress(signatures: Sequence[str], *,
                same_signature_limit: int = 3) -> dict[str, Any]:
    """No-progress = consecutive same signature at the A5 limit, or
    an oscillating cycle (M4)."""
    if same_signature_limit < 3:
        raise LoopError("A5 same-signature limit must be >= 3 for B3")
    consecutive = 0
    for sig in reversed(list(signatures)):
        if signatures and sig == signatures[-1]:
            consecutive += 1
        else:
            break
    osc = detect_oscillation(signatures)
    return {"no_progress": consecutive >= same_signature_limit
            or osc["oscillating"],
            "consecutive_same_signature": consecutive,
            "oscillation": osc}


# --- start validation + limit stop (6.2/6.3, B3b acceptance)
def validate_b3_start(*, same_signature_limit: int) -> None:
    """Trigger point is the 2nd same signature; a limit below 3
    would stop before the replan candidate can be evaluated."""
    if same_signature_limit < 3:
        raise LoopError(
            "A5 same-signature limit must be >= 3 for B3; "
            "refusing to start")


def evaluate_gen_stop(gen: Mapping[str, Any], *,
                      signatures: Sequence[str],
                      tokens_used: int,
                      max_repair_rounds: int,
                      max_tokens: int,
                      same_signature_limit: int = 3) -> dict[str, Any]:
    """Multi-dimensional budget, no conversion between dimensions:
    whichever exhausts first stops (H2). Three limit scenarios:
    repair rounds, no-progress (same/oscillating), total tokens."""
    validate_b3_start(same_signature_limit=same_signature_limit)
    check_outer_attempts(gen)
    progress = no_progress(signatures,
                           same_signature_limit=same_signature_limit)
    exhausted = None
    if gen.get("repair_rounds", 0) >= max_repair_rounds:
        exhausted = "repair_rounds"
    elif progress["no_progress"]:
        exhausted = "no_progress"
    elif tokens_used >= max_tokens:
        exhausted = "total_tokens"
    return {"stop": exhausted is not None,
            "exhausted_dimension": exhausted,
            "repair_rounds": gen.get("repair_rounds", 0),
            "outer_replans_used": gen.get("outer_replans_used", 0),
            "tokens_used": tokens_used,
            "progress": progress,
            # outer replan never resets these counters (6.2 rule 3)
            "counters_reset": False}


__all__ = [
    "SEMANTIC_RISK_FIELDS", "SKETCH_FIELDS", "GENERATION_STEPS",
    "MAX_INVALID_OUTER_ATTEMPTS", "MAX_EVIDENCE_ITEMS",
    "MAX_EVIDENCE_TOKENS", "OUTER_ADMITTED",
    "validate_strategy_sketch", "sketch_diff", "validate_outer_replan",
    "check_outer_attempts", "select_evidence", "detect_oscillation",
    "no_progress", "validate_b3_start", "evaluate_gen_stop",
]
