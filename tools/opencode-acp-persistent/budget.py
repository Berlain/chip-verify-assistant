"""Context-budget awareness for the OpenCode ACP adapter.

Locked project口径: default input 32K, bare cap 64K. This module
never raises those defaults. Callers may pass an explicit budget;
values above the cap are clamped and marked, never silently
accepted. Approaching or exceeding the active budget is logged
and warned; work is not blocked (observe-only).
"""
from __future__ import annotations

from typing import Any, Mapping

# 32K default / 64K cap, matching pack_context lookup default and
# the bare input_budget ceiling. 1024-based, same as the rest of
# the repo's budget tables.
DEFAULT_INPUT_BUDGET = 32 * 1024
INPUT_BUDGET_CAP = 64 * 1024
WARN_RATIO = 0.8


class BudgetError(ValueError):
    """Invalid budget request (names the field)."""


def resolve_input_budget(requested: int | None = None) -> dict[str, Any]:
    """Return the effective input budget.

    None -> locked 32K default.
    Explicit values above 64K are clamped and marked budget_clamped.
    Explicit values above 32K are allowed only because the caller
    asked; the default itself is never raised.
    """
    if requested is None:
        return {
            "input_budget": DEFAULT_INPUT_BUDGET,
            "requested_input_budget": None,
            "budget_clamped": False,
            "default_raised": False,
        }
    try:
        value = int(requested)
    except (TypeError, ValueError) as exc:
        raise BudgetError("input_budget must be an integer") from exc
    if value <= 0:
        raise BudgetError("input_budget must be positive")
    clamped = value > INPUT_BUDGET_CAP
    effective = INPUT_BUDGET_CAP if clamped else value
    return {
        "input_budget": effective,
        "requested_input_budget": value,
        "budget_clamped": clamped,
        "default_raised": False,
    }


def assess_tokens(used: int | None, budget: Mapping[str, Any]) -> dict[str, Any]:
    """Compare a token count with the active budget. Never blocks."""
    limit = int(budget["input_budget"])
    count = 0 if used is None else int(used)
    approaching = count >= int(limit * WARN_RATIO)
    over_budget = count > limit
    over_cap = count > INPUT_BUDGET_CAP
    over_default = count > DEFAULT_INPUT_BUDGET
    warning = None
    if over_cap:
        warning = (
            f"input tokens {count} exceed the locked 64K cap "
            f"({INPUT_BUDGET_CAP}); default remains {DEFAULT_INPUT_BUDGET}"
        )
    elif over_budget:
        warning = (
            f"input tokens {count} exceed the active budget {limit}; "
            f"locked default is {DEFAULT_INPUT_BUDGET}, cap {INPUT_BUDGET_CAP}"
        )
    elif approaching:
        warning = (
            f"input tokens {count} are at or above {int(WARN_RATIO * 100)}% "
            f"of budget {limit}"
        )
    return {
        "used": count,
        "input_budget": limit,
        "approaching": approaching,
        "over_budget": over_budget,
        "over_default": over_default,
        "over_cap": over_cap,
        "warning": warning,
        "default_raised": False,
    }


def usage_input_tokens(usage: Mapping[str, Any] | None) -> int | None:
    if not usage:
        return None
    if "inputTokens" in usage and usage["inputTokens"] is not None:
        return int(usage["inputTokens"])
    return None
