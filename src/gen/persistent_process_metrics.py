"""Persistent-session stage B (O-9 remainder): process metrics.

A0 landed the minimum metering the A stages needed (polling,
tool-return ranking, read blocks, wait compliance). Stage B
completes the plan section 5 set: MCP call rate/correctness,
next_actions adoption, coordination-overhead share, dispatch
trigger distribution, main-peak-per-round slope, metric
completeness, and quality guardrails with denominator discipline
(timeout/blocked/cancelled/sample-replaced never leave the
denominator).

Slope discipline (plan stage B acceptance): one follow-up round
= one incremental-evidence injection to the next gate verdict;
the slope is the linear fit of per-round single-request prompt
P95 against round index. Below MIN_SLOPE_POINTS round
observations the meter returns the raw curve and refuses a slope
conclusion -- 4 questions x 1 round cannot estimate a slope, and
this module will not pretend otherwise.

Deterministic only. Every record carries experiment_id so
formal aggregation can exclude experiment namespaces.
"""
from __future__ import annotations

from typing import Mapping, Sequence

MODES = ("off", "observe")
DISPATCH_TRIGGERS = ("generate", "repair", "review", "debug",
                     "small_task_self")
OUTCOMES = ("quality_gate_met", "failed", "blocked", "timeout",
            "cancelled", "sample_replaced")
# Minimum round observations before a slope is reported at all.
# Declared calibration placeholder: the ablation preregistration
# freezes the real sample size; below this, raw curve only.
MIN_SLOPE_POINTS = 8
METRIC_FAMILIES = ("mcp", "next_actions", "coordination",
                   "dispatch_triggers", "round_peaks",
                   "quality_guardrails")


class ProcessMetricsError(ValueError):
    pass


def _check_nonneg_number(name, value):
    if isinstance(value, bool) or \
            not isinstance(value, (int, float)) or value < 0:
        raise ProcessMetricsError(
            f"{name} must be a non-negative number")


def linear_slope(points: Sequence[tuple[float, float]]):
    """Least-squares slope; None when x has no spread."""
    n = len(points)
    if n < 2:
        return None
    mean_x = sum(p[0] for p in points) / n
    mean_y = sum(p[1] for p in points) / n
    denom = sum((p[0] - mean_x) ** 2 for p in points)
    if denom == 0:
        return None
    return sum((p[0] - mean_x) * (p[1] - mean_y)
               for p in points) / denom


class ProcessMeter:
    def __init__(self, *, experiment_id, mode="observe"):
        if mode not in MODES:
            raise ProcessMetricsError(
                f"unknown mode {mode!r}, expected {MODES}")
        if not experiment_id or not isinstance(experiment_id,
                                               str):
            raise ProcessMetricsError(
                "experiment_id required (formal aggregation "
                "excludes experiment namespaces)")
        self.mode = mode
        self.experiment_id = experiment_id
        self._mcp_opportunities = 0
        self._mcp_calls = 0
        self._mcp_correct = 0
        self._next_given = 0
        self._next_adopted = 0
        self._next_deviated = 0
        self._coordination_seconds = 0.0
        self._task_wall_seconds = 0.0
        self._dispatch_triggers: dict[str, int] = {}
        self._round_peaks: list[dict] = []
        self._outcomes: dict[str, int] = {}

    def _active(self):
        return self.mode != "off"

    # -- MCP call rate / correctness (plan section 5) ----------
    def record_mcp_opportunity(self, count=1):
        if isinstance(count, bool) or not isinstance(count, int) \
                or count < 0:
            raise ProcessMetricsError(
                "opportunity count must be a non-negative int")
        if self._active():
            self._mcp_opportunities += count

    def record_mcp_call(self, *, correct: bool):
        if self._active():
            self._mcp_calls += 1
            self._mcp_correct += int(bool(correct))

    # -- next_actions adoption ---------------------------------
    def record_next_actions(self, *, adopted: bool):
        if self._active():
            self._next_given += 1
            if adopted:
                self._next_adopted += 1
            else:
                self._next_deviated += 1

    # -- coordination overhead ---------------------------------
    def record_wall(self, *, coordination_seconds,
                    task_wall_seconds):
        _check_nonneg_number("coordination_seconds",
                             coordination_seconds)
        _check_nonneg_number("task_wall_seconds",
                             task_wall_seconds)
        if coordination_seconds > task_wall_seconds:
            raise ProcessMetricsError(
                "coordination cannot exceed task wall clock")
        if self._active():
            self._coordination_seconds += coordination_seconds
            self._task_wall_seconds += task_wall_seconds

    # -- dispatch trigger distribution -------------------------
    def record_dispatch(self, *, trigger):
        if trigger not in DISPATCH_TRIGGERS:
            raise ProcessMetricsError(
                f"unknown trigger {trigger!r}, expected "
                f"{DISPATCH_TRIGGERS}")
        if self._active():
            self._dispatch_triggers[trigger] = \
                self._dispatch_triggers.get(trigger, 0) + 1

    # -- main peak per round -----------------------------------
    def record_round_peak(self, *, round_index, prompt_p95):
        if isinstance(round_index, bool) or \
                not isinstance(round_index, int) or \
                round_index < 0:
            raise ProcessMetricsError(
                "round_index must be a non-negative int")
        _check_nonneg_number("prompt_p95", prompt_p95)
        if self._active():
            self._round_peaks.append({
                "round_index": round_index,
                "prompt_p95": prompt_p95})

    # -- quality guardrails / denominator ----------------------
    def record_outcome(self, *, outcome):
        if outcome not in OUTCOMES:
            raise ProcessMetricsError(
                f"unknown outcome {outcome!r}, expected "
                f"{OUTCOMES}")
        if self._active():
            self._outcomes[outcome] = \
                self._outcomes.get(outcome, 0) + 1

    def slope_report(self):
        points = sorted(
            (r["round_index"], r["prompt_p95"])
            for r in self._round_peaks)
        sufficient = len(points) >= MIN_SLOPE_POINTS and \
            len({p[0] for p in points}) >= 2
        return {
            "round_points": [
                {"round_index": x, "prompt_p95": y}
                for x, y in points],
            "points": len(points),
            "min_points_for_slope": MIN_SLOPE_POINTS,
            "sufficient": sufficient,
            "slope_tokens_per_round": (
                round(linear_slope(points), 2)
                if sufficient and linear_slope(points)
                is not None else None),
            "note": ("slope reported" if sufficient else
                     "raw curve only: sample insufficient to "
                     "estimate slope, no slope conclusion"),
        }

    def report(self):
        families_present = {
            "mcp": self._mcp_opportunities > 0 or
                   self._mcp_calls > 0,
            "next_actions": self._next_given > 0,
            "coordination": self._task_wall_seconds > 0,
            "dispatch_triggers": bool(self._dispatch_triggers),
            "round_peaks": bool(self._round_peaks),
            "quality_guardrails": bool(self._outcomes),
        }
        present = [f for f in METRIC_FAMILIES
                   if families_present[f]]
        dispatches = sum(self._dispatch_triggers.values())
        denominator = sum(self._outcomes.values())
        return {
            "experiment_id": self.experiment_id,
            "mode": self.mode,
            "mcp": {
                "opportunities": self._mcp_opportunities,
                "calls": self._mcp_calls,
                "call_rate": (
                    round(self._mcp_calls /
                          self._mcp_opportunities, 4)
                    if self._mcp_opportunities else None),
                "correctness_rate": (
                    round(self._mcp_correct / self._mcp_calls, 4)
                    if self._mcp_calls else None),
            },
            "next_actions": {
                "given": self._next_given,
                "adopted": self._next_adopted,
                "deviated": self._next_deviated,
                "adoption_rate": (
                    round(self._next_adopted / self._next_given, 4)
                    if self._next_given else None),
            },
            "coordination": {
                "coordination_seconds":
                    self._coordination_seconds,
                "task_wall_seconds": self._task_wall_seconds,
                "overhead_share": (
                    round(self._coordination_seconds /
                          self._task_wall_seconds, 4)
                    if self._task_wall_seconds else None),
            },
            "dispatch_triggers": {
                trigger: {
                    "count": self._dispatch_triggers.get(
                        trigger, 0),
                    "share": (
                        round(self._dispatch_triggers.get(
                            trigger, 0) / dispatches, 4)
                        if dispatches else 0),
                } for trigger in DISPATCH_TRIGGERS},
            "dispatches_total": dispatches,
            "main_peak_slope": self.slope_report(),
            "quality_guardrails": {
                "denominator": denominator,
                "outcomes": {o: self._outcomes.get(o, 0)
                             for o in OUTCOMES},
                "quality_gate_met_rate": (
                    round(self._outcomes.get(
                        "quality_gate_met", 0) / denominator, 4)
                    if denominator else None),
            },
            "metric_completeness": {
                "families_present": present,
                "families_missing": [
                    f for f in METRIC_FAMILIES
                    if not families_present[f]],
                "completeness_rate": round(
                    len(present) / len(METRIC_FAMILIES), 4),
            },
        }
