"""Persistent-session stage C2: form-comparison analysis.

C2 compares, same configuration paired per question:
  persistent  -- one persistent main session, subagent dispatch,
                 same-session incremental-evidence follow-ups;
  per_step    -- a fresh main session per step (the metering-
                 clean evaluation form used so far).
C2 is deliberately separate from C1 (actor authentication):
running both changes at once would confound the comparison
(plan stage C, review medium-8).

This module is the deterministic analysis layer only. It
validates paired run records, keeps every sample in the
denominator (timeout/blocked/cancelled/sample_replaced never
vanish), reports paired differences, and *refuses* a
non-inferiority conclusion below the preregistered pair count
or when configurations differ within a pair -- small samples
get descriptive numbers, not verdicts. Exploratory口径:
results never merge with formal scores.
"""
from __future__ import annotations

import statistics
from typing import Any, Mapping, Sequence

FORMS = ("persistent", "per_step")
OUTCOMES = ("quality_gate_met", "failed", "timeout", "blocked",
            "cancelled", "sample_replaced")

# Preregistered defaults (see C2 preregistration doc; changing
# them after seeing data invalidates the comparison).
MIN_PAIRS_FOR_CONCLUSION = 8
WALL_NONINFERIORITY_RATIO = 1.25   # persistent/per_step median
QUALITY_NONINFERIORITY = 0         # met-count may not be lower

_RECORD_FIELDS = {
    "question_id", "form", "outcome", "wall_clock_s",
    "main_peak_context", "subagent_peak_context",
    "repair_rounds", "followup_rounds", "compactions",
    "config_id", "experiment_id",
}


class FormCompareError(ValueError):
    pass


def _check_record(record, index):
    if not isinstance(record, Mapping):
        raise FormCompareError(f"records[{index}] must be object")
    unknown = set(record) - _RECORD_FIELDS
    if unknown:
        raise FormCompareError(
            f"records[{index}] unknown fields {sorted(unknown)}")
    for field in ("question_id", "config_id", "experiment_id"):
        if not isinstance(record.get(field), str) \
                or not record[field].strip():
            raise FormCompareError(
                f"records[{index}].{field} required string")
    if record.get("form") not in FORMS:
        raise FormCompareError(
            f"records[{index}].form must be one of {FORMS}")
    if record.get("outcome") not in OUTCOMES:
        raise FormCompareError(
            f"records[{index}].outcome must be one of {OUTCOMES}")
    for field in ("wall_clock_s", "main_peak_context",
                  "subagent_peak_context", "repair_rounds",
                  "followup_rounds", "compactions"):
        value = record.get(field)
        if not isinstance(value, (int, float)) \
                or isinstance(value, bool) or value < 0:
            raise FormCompareError(
                f"records[{index}].{field} must be number >= 0")


def pair_records(records: Sequence[Mapping[str, Any]]):
    """Group into {question_id: {form: record}}; a question
    missing either arm, or with duplicate arms, is an error --
    unpaired samples cannot quietly drop out."""
    pairs: dict[str, dict[str, Any]] = {}
    for i, record in enumerate(records):
        _check_record(record, i)
        slot = pairs.setdefault(record["question_id"], {})
        if record["form"] in slot:
            raise FormCompareError(
                f"duplicate {record['form']} record for "
                f"{record['question_id']!r}")
        slot[record["form"]] = dict(record)
    for qid, slot in pairs.items():
        if set(slot) != set(FORMS):
            raise FormCompareError(
                f"question {qid!r} missing arm(s) "
                f"{sorted(set(FORMS) - set(slot))}; unpaired "
                "samples stay in the denominator, fix the run "
                "record instead of dropping it")
        if slot["persistent"]["config_id"] \
                != slot["per_step"]["config_id"]:
            raise FormCompareError(
                f"question {qid!r} arms ran different "
                "config_id; same-configuration pairing violated")
    return pairs


def _median(values):
    return statistics.median(values) if values else None


def compare_forms(records, *,
                  min_pairs=MIN_PAIRS_FOR_CONCLUSION,
                  wall_ratio_limit=WALL_NONINFERIORITY_RATIO):
    """Paired descriptive comparison + gated conclusion.

    Conclusion is only emitted at/above min_pairs; below that
    ``conclusion`` is None with the reason stated. Quality is
    compared as met-count over the full denominator."""
    pairs = pair_records(records)
    n = len(pairs)
    per_form = {}
    for form in FORMS:
        rows = [slot[form] for slot in pairs.values()]
        per_form[form] = {
            "n": len(rows),
            "quality_gate_met": sum(
                r["outcome"] == "quality_gate_met" for r in rows),
            "outcomes": {o: sum(r["outcome"] == o for r in rows)
                         for o in OUTCOMES},
            "wall_clock_s_median": _median(
                [r["wall_clock_s"] for r in rows]),
            "main_peak_context_median": _median(
                [r["main_peak_context"] for r in rows]),
            "main_peak_context_max": max(
                (r["main_peak_context"] for r in rows),
                default=None),
            "subagent_peak_context_median": _median(
                [r["subagent_peak_context"] for r in rows]),
            "repair_rounds_median": _median(
                [r["repair_rounds"] for r in rows]),
            "compactions_total": sum(
                r["compactions"] for r in rows),
        }
    wall_diffs = [
        slot["persistent"]["wall_clock_s"]
        - slot["per_step"]["wall_clock_s"]
        for slot in pairs.values()]
    peak_diffs = [
        slot["persistent"]["main_peak_context"]
        - slot["per_step"]["main_peak_context"]
        for slot in pairs.values()]
    both_met = sum(
        slot["persistent"]["outcome"] == "quality_gate_met"
        and slot["per_step"]["outcome"] == "quality_gate_met"
        for slot in pairs.values())
    persistent_only = sum(
        slot["persistent"]["outcome"] == "quality_gate_met"
        and slot["per_step"]["outcome"] != "quality_gate_met"
        for slot in pairs.values())
    per_step_only = sum(
        slot["per_step"]["outcome"] == "quality_gate_met"
        and slot["persistent"]["outcome"] != "quality_gate_met"
        for slot in pairs.values())

    base_wall = per_form["per_step"]["wall_clock_s_median"]
    wall_ratio = None
    if base_wall:
        wall_ratio = (per_form["persistent"]
                      ["wall_clock_s_median"] / base_wall)
    quality_delta = (per_form["persistent"]["quality_gate_met"]
                     - per_form["per_step"]["quality_gate_met"])

    if n < min_pairs:
        conclusion = None
        reason = (f"{n} pair(s) < preregistered minimum "
                  f"{min_pairs}; descriptive only, no "
                  "non-inferiority conclusion")
    else:
        wall_ok = wall_ratio is not None \
            and wall_ratio <= wall_ratio_limit
        quality_ok = quality_delta >= -QUALITY_NONINFERIORITY
        conclusion = {
            "persistent_noninferior": bool(wall_ok and quality_ok),
            "wall_ok": bool(wall_ok),
            "quality_ok": bool(quality_ok),
            "wall_ratio_limit": wall_ratio_limit,
        }
        reason = "preregistered pair count met"
    return {
        "pairs": n,
        "denominator": n,
        "per_form": per_form,
        "paired": {
            "wall_diff_median_s": _median(wall_diffs),
            "main_peak_diff_median": _median(peak_diffs),
            "both_met": both_met,
            "persistent_only_met": persistent_only,
            "per_step_only_met": per_step_only,
            "quality_delta_met_count": quality_delta,
            "wall_median_ratio_persistent_over_per_step":
                wall_ratio,
        },
        "conclusion": conclusion,
        "conclusion_reason": reason,
        "scope": ("exploratory form comparison; not merged with "
                  "formal scores; cloud magnitude does not "
                  "extrapolate on-site"),
    }
