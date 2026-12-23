"""M0 envelope/receipt tests + scripted必失败 pressure + budget
measurement helper (multi-agent design sections 4/5/9, high-1/2/6).

Zero model cost: every case is scripted to fail deterministically;
no generation, no gate, no tools are run. Thresholds below are
declared before measurement (design section 9: test前定阈值);
the measurement test prints the numbers the budget report cites.
"""
import json
import os
import statistics
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.envelope import (  # noqa: E402
    EnvelopeError, attempt_key, dedupe_receipts, envelope_errors,
    estimate_tokens_chars4, find_duplicate_receipt,
    find_idempotency_conflict, is_duplicate_receipt, make_envelope,
    make_receipt, receipt_errors, receipt_key, receipt_summary,
    render_receipt_summary, repair_dispatch, repair_receipt,
    validate_envelope, validate_receipt,
)
from gen.loop import FAILURE_CLASSES, evidence_package, tb_repair_prompt  # noqa: E402
from ingest.chunk import estimate_tokens as repo_estimate_tokens  # noqa: E402

# --- predeclared thresholds (chars/4口径, see envelope docstring)
MAX_TYPICAL_SUMMARY_TOKENS = 256   # one typical receipt summary
MAX_WORST_SUMMARY_TOKENS = 384     # summary of a caps-max receipt
MAIN_SESSION_TARGET_TOKENS = 32 * 1024
SPOT_CHECK_RESERVE_TOKENS = 4096   #定点取段预留 (assumption)
# Fixed main-session overhead (system prompt + tool definitions)
# is not measurable from receipts; sensitivity scenarios only.
FIXED_OVERHEAD_SCENARIOS = (0, 8192, 16384)

HASH = "a" * 64
FAILURE_CYCLE = ("tb_quality:compile_error",
                 "tb_quality:gold_false_positive",
                 "tb_quality:weak_kill", "sim:behavior")


def scripted_receipt(case_idx, round_no):
    """One必失败 receipt: gate still failing after this round.
    Content lengths are round-invariant so growth accounting
    measures count, not text drift."""
    failure = FAILURE_CYCLE[case_idx % len(FAILURE_CYCLE)]
    return make_receipt(
        task_id=f"case_{case_idx:03d}", attempt=round_no + 1,
        execution_status="done",
        conclusion=(f"round {round_no} gate still failing "
                    f"({failure}); evidence by reference only"),
        artifacts=[{"path": f"gen/case_{case_idx:03d}/tb/case_tb.sv",
                    "sha256": HASH, "authoritative": True},
                   {"path": f"gen/case_{case_idx:03d}/rtl/case.sv",
                    "sha256": "b" * 64}],
        verdict_refs=[f"verdict_gate_{case_idx:03d}_{round_no}",
                      f"verdict_kill_{case_idx:03d}_{round_no}"],
        failure_class=failure,
        open_items=["gold baseline mismatch unresolved",
                    "kill below threshold, checks not strengthened"],
        metering={"wall_clock_s": 1800, "queue_wait_s": 120,
                  "gate_wait_s": 45, "peak_context": 146025,
                  "compactions": 0, "evidence_share": 0.1})


def scripted_case_receipts(case_idx, repair_rounds):
    """Generation receipt + one receipt per repair round."""
    return [scripted_receipt(case_idx, r)
            for r in range(repair_rounds + 1)]


def summary_tokens(receipt):
    return estimate_tokens_chars4(render_receipt_summary(receipt))


def measure_main_session(n_cases, repair_rounds,
                         token_fn=estimate_tokens_chars4):
    """Main-session accumulation under two retention rules:
    latest summary per case (closed/older sunk by reference) vs
    every receipt summary retained. Counted separately per
    design section 9 (随轮次 / 随任务数分开验收)."""
    latest = 0
    retained_all = 0
    for idx in range(n_cases):
        receipts = scripted_case_receipts(idx, repair_rounds)
        latest += token_fn(render_receipt_summary(receipts[-1]))
        retained_all += sum(
            token_fn(render_receipt_summary(r)) for r in receipts)
    return {"cases": n_cases, "repair_rounds": repair_rounds,
            "latest_only_tokens": latest,
            "retain_all_tokens": retained_all}


def worst_case_receipt():
    """Receipt at every schema cap: summary bound witness."""
    return make_receipt(
        task_id="t" * 128, attempt=9, execution_status="failed",
        exit_reason="x" * 300, conclusion="c" * 500,
        artifacts=[{"path": "gen/" + "p" * 120 + ".sv",
                    "sha256": HASH}] * 16,
        verdict_refs=["v" * 128] * 16,
        failure_class="tb_quality:gold_false_positive",
        open_items=["o" * 200] * 8,
        metering={"wall_clock_s": 99999, "peak_context": 131072,
                  "compactions": 3})


def valid_envelope(**overrides):
    env = {"schema_version": 1, "task_id": "t1", "attempt": 1,
           "idempotency_key": "idem_1", "role": "repair",
           "goal": "repair tb_quality:weak_kill"}
    env.update(overrides)
    return env


def valid_receipt(**overrides):
    rec = {"schema_version": 1, "task_id": "t1", "attempt": 1,
           "execution_status": "done",
           "conclusion": "gate still failing, evidence attached"}
    rec.update(overrides)
    return rec


class EnvelopeSchemaTest(unittest.TestCase):
    def test_defaults_normalized(self):
        env = validate_envelope(valid_envelope())
        self.assertEqual(env["data_class"], "local_only")
        self.assertIsNone(env["parent_task_id"])
        self.assertEqual(env["budget"], {"tier": "debug",
                                         "wall_clock_s": 1200,
                                         "max_rounds": 3})
        self.assertEqual(env["stop"]["same_signature"], 2)
        self.assertEqual(env["inputs"]["evidence_ref"], None)

    def test_full_envelope_round_trip(self):
        env = make_envelope(
            task_id="t9", role="generate", goal="generate uart",
            case_id="uart_v1", write_scope=["gen/uart_v1/rtl/*.sv"],
            spec_refs=["specs/uart_v1.md#semantics"],
            artifact_refs=[{"path": "gen/uart_v1/rtl/uart.sv",
                            "sha256": HASH.upper()}],
            evidence_ref="ev_0123456789ab", tier="locate")
        self.assertEqual(validate_envelope(env), env)
        self.assertEqual(
            env["inputs"]["artifact_refs"][0]["sha256"], HASH)
        self.assertEqual(json.loads(json.dumps(env)), env)

    def test_negative_schema_structured_errors(self):
        bad_cases = [
            ({"schema_version": 2}, "schema_version"),
            ({"task_id": ""}, "task_id"),
            ({"attempt": 0}, "attempt"),
            ({"attempt": True}, "attempt"),
            ({"role": "planner"}, "role"),
            ({"data_class": "secret"}, "data_class"),
            ({"goal": "x" * 501}, "goal"),
            ({"surprise": 1}, "surprise"),
            ({"write_scope": ["/abs/path/*.sv"]}, "write_scope[0]"),
            ({"write_scope": ["gen/../escape.sv"]}, "write_scope[0]"),
            ({"budget": {"tier": "huge"}}, "budget.tier"),
            ({"budget": {"wall_clock_s": 0}}, "budget.wall_clock_s"),
            ({"budget": {"max_rounds": 0}}, "budget.max_rounds"),
            ({"stop": {"same_signature": 0}}, "stop.same_signature"),
            ({"inputs": {"artifact_refs": [{"path": "gen/x.sv",
                                            "sha256": "zz"}]}},
             "inputs.artifact_refs[0].sha256"),
        ]
        for override, field in bad_cases:
            errors = envelope_errors(valid_envelope(**override))
            self.assertIn(field, [e["field"] for e in errors],
                          (override, errors))
            with self.assertRaises(EnvelopeError) as ctx:
                validate_envelope(valid_envelope(**override))
            self.assertTrue(ctx.exception.errors)

    def test_data_class_cloud_dispatch_rejected(self):
        # high-6 negative: default local_only must not go to cloud.
        for env in (valid_envelope(),
                    valid_envelope(data_class="local_only")):
            errors = envelope_errors(env, executor_class="cloud")
            self.assertIn("data_class_cloud_forbidden",
                          [e["code"] for e in errors])
            with self.assertRaises(EnvelopeError):
                validate_envelope(env, executor_class="cloud")
            validate_envelope(env, executor_class="local")
        public = valid_envelope(data_class="public_corpus")
        validate_envelope(public, executor_class="cloud")
        with self.assertRaises(EnvelopeError):
            validate_envelope(public, executor_class="orbit")


class ReceiptSchemaTest(unittest.TestCase):
    def test_defaults_and_round_trip(self):
        rec = validate_receipt(valid_receipt())
        self.assertEqual(rec["retryable"], False)
        self.assertIsNone(rec["failure_class"])
        self.assertEqual(rec["metering"]["peak_context"], 0)
        self.assertEqual(json.loads(json.dumps(rec)), rec)

    def test_negative_schema(self):
        bad_cases = [
            ({"execution_status": "passed"}, "execution_status"),
            ({"execution_status": "timeout"}, "exit_reason"),
            ({"conclusion": "x" * 501}, "conclusion"),
            ({"failure_class": "model_says_bad"}, "failure_class"),
            ({"artifacts": [{"path": "/abs/x.sv", "sha256": HASH}]},
             "artifacts[0].path"),
            ({"artifacts": [{"path": "gen/x.sv", "sha256": "abc"}]},
             "artifacts[0].sha256"),
            ({"open_items": ["x"] * 9}, "open_items"),
            ({"metering": {"evidence_share": 1.5}},
             "metering.evidence_share"),
            ({"metering": {"peak_context": -1}},
             "metering.peak_context"),
            ({"metering": {"compactions": 0.5}},
             "metering.compactions"),
            ({"surprise": 1}, "surprise"),
        ]
        for override, field in bad_cases:
            errors = receipt_errors(valid_receipt(**override))
            self.assertIn(field, [e["field"] for e in errors],
                          (override, errors))

    def test_non_done_states_are_first_class(self):
        for status in ("blocked", "failed", "timeout", "killed",
                       "cancelled"):
            rec = make_receipt(task_id="t1", attempt=2,
                               execution_status=status,
                               exit_reason=f"scripted {status}",
                               retryable=status in ("timeout",
                                                    "blocked"),
                               conclusion="no verdict claimed")
            self.assertEqual(rec["execution_status"], status)


class IdempotencyTest(unittest.TestCase):
    def test_duplicate_receipt_detection(self):
        first = scripted_receipt(0, 0)
        replay = scripted_receipt(0, 0)
        nxt = scripted_receipt(0, 1)
        self.assertEqual(receipt_key(first), attempt_key("case_000", 1))
        self.assertIsNotNone(find_duplicate_receipt([first], replay))
        self.assertIsNone(find_duplicate_receipt([first], nxt))
        self.assertTrue(is_duplicate_receipt([receipt_key(first)],
                                             replay))
        kept, duplicates = dedupe_receipts([first, replay, nxt])
        self.assertEqual([receipt_key(r) for r in kept],
                         [("case_000", 1), ("case_000", 2)])
        self.assertEqual(len(duplicates), 1)

    def test_idempotency_key_conflict(self):
        env = make_envelope(task_id="t1", role="repair", goal="g")
        same = dict(env)
        other = make_envelope(task_id="t2", role="repair", goal="g",
                              idempotency_key=env["idempotency_key"])
        self.assertIsNone(find_idempotency_conflict([env], same))
        self.assertIsNotNone(find_idempotency_conflict([env], other))


class RepairDispatchTest(unittest.TestCase):
    def test_envelope_and_prompt_unchanged(self):
        evidence = evidence_package("tb_quality:weak_kill",
                                    "tb_quality", "killed 2/6",
                                    localized=False)
        dispatch = repair_dispatch("tb_quality:weak_kill", evidence,
                                   task_id="t7", attempt=2,
                                   case_id="spi_master_v1")
        env = dispatch["envelope"]
        self.assertEqual(env["role"], "repair")
        self.assertEqual(env["write_scope"],
                         list(FAILURE_CLASSES
                              ["tb_quality:weak_kill"][2]))
        self.assertEqual(env["inputs"]["evidence_ref"],
                         evidence["evidence_id"])
        # Prompt content itself is not changed by the thin layer.
        self.assertEqual(dispatch["prompt"],
                         tb_repair_prompt("tb_quality:weak_kill",
                                          evidence))

    def test_terminal_and_unknown_not_dispatched(self):
        for failure in ("safety:escape", "spec:defect", "nope"):
            with self.assertRaises(EnvelopeError):
                repair_dispatch(failure, task_id="t7")

    def test_repair_receipt_bound_to_envelope(self):
        env = repair_dispatch("sim:behavior", task_id="t8",
                              attempt=3)["envelope"]
        rec = repair_receipt(
            env, execution_status="done",
            conclusion="still failing sim:behavior",
            failure_class="sim:behavior",
            verdict_refs=["verdict_gate_1"])
        self.assertEqual((rec["task_id"], rec["attempt"]), ("t8", 3))
        with self.assertRaises(EnvelopeError):
            repair_receipt(env, execution_status="done",
                           conclusion="x", failure_class="invented")


class ScriptedPressureTest(unittest.TestCase):
    """high-2:必失败 pressure; main session accumulates only
    bounded summaries, accounted by rounds and by tasks."""

    def test_summary_size_bounds(self):
        typical = [summary_tokens(r)
                   for idx in range(20)
                   for r in scripted_case_receipts(idx, 3)]
        self.assertLessEqual(max(typical),
                             MAX_TYPICAL_SUMMARY_TOKENS)
        worst = worst_case_receipt()
        self.assertLessEqual(summary_tokens(worst),
                             MAX_WORST_SUMMARY_TOKENS)
        summary = receipt_summary(worst)
        self.assertEqual(summary["open_count"], 8)
        self.assertEqual(len(summary["open_items"]), 2)

    def test_rounds_growth_bounded_latest_only(self):
        by_rounds = {r: measure_main_session(20, r)
                     for r in (0, 1, 3)}
        # Latest-only: 3 repair rounds cost the main session no
        # more than 0 rounds (older summaries sunk by reference).
        self.assertLessEqual(
            by_rounds[3]["latest_only_tokens"],
            by_rounds[0]["latest_only_tokens"] * 1.05)
        # Retain-all grows, but each round's increment is bounded
        # by one summary cap per case -- never process detail.
        increment = (by_rounds[3]["retain_all_tokens"]
                     - by_rounds[0]["retain_all_tokens"])
        self.assertLessEqual(increment,
                             3 * 20 * MAX_TYPICAL_SUMMARY_TOKENS)
        self.assertGreater(by_rounds[3]["retain_all_tokens"],
                           by_rounds[3]["latest_only_tokens"])

    def test_parallel_open_cases(self):
        for n_cases in (10, 50, 100):
            measured = measure_main_session(n_cases, 3)
            self.assertLessEqual(
                measured["latest_only_tokens"],
                n_cases * MAX_TYPICAL_SUMMARY_TOKENS)
        fifty = measure_main_session(50, 3)
        self.assertLess(fifty["latest_only_tokens"]
                        + SPOT_CHECK_RESERVE_TOKENS,
                        MAIN_SESSION_TARGET_TOKENS)

    def test_restart_resume_no_reaccumulation(self):
        envelopes = [repair_dispatch(
            FAILURE_CYCLE[idx % len(FAILURE_CYCLE)],
            task_id=f"case_{idx:03d}", attempt=1,
            case_id=f"case_{idx:03d}")["envelope"]
            for idx in range(10)]
        receipts = [scripted_receipt(idx, 0) for idx in range(10)]
        before = sum(summary_tokens(r) for r in receipts)
        # Restart: only serialized records survive.
        envelopes = [validate_envelope(e) for e in
                     json.loads(json.dumps(envelopes))]
        receipts = [validate_receipt(r) for r in
                    json.loads(json.dumps(receipts))]
        # Replay after restart is a duplicate, not new accumulation.
        kept, duplicates = dedupe_receipts(
            receipts + [scripted_receipt(0, 0)])
        self.assertEqual((len(kept), len(duplicates)), (10, 1))
        self.assertEqual(sum(summary_tokens(r) for r in kept), before)
        # Continue: next attempt dispatches and receipts normally.
        env = repair_dispatch("tb_quality:weak_kill",
                              task_id="case_000", attempt=2,
                              case_id="case_000")["envelope"]
        rec = repair_receipt(env, execution_status="done",
                             conclusion="still failing after restart",
                             failure_class="tb_quality:weak_kill")
        self.assertIsNone(find_duplicate_receipt(kept, rec))
        self.assertLessEqual(summary_tokens(rec),
                             MAX_TYPICAL_SUMMARY_TOKENS)


class BudgetMeasurementTest(unittest.TestCase):
    """high-1 measurement helper; prints the cited numbers."""

    def test_measure_and_report(self):
        samples = [render_receipt_summary(r)
                   for idx in range(100)
                   for r in scripted_case_receipts(idx, 3)]
        chars4 = sorted(estimate_tokens_chars4(s) for s in samples)
        repo = sorted(repo_estimate_tokens(s) for s in samples)
        scenarios = [measure_main_session(n, r)
                     for n in (10, 50, 100) for r in (0, 1, 3)]
        scenarios_repo = [
            measure_main_session(n, r,
                                 token_fn=repo_estimate_tokens)
            for n in (10, 50, 100) for r in (0, 1, 3)]
        # Capacity uses the repo口径 p95 (conservative: it runs
        # ~20% above chars/4 on these JSON summaries).
        p95 = chars4[int(0.95 * len(chars4)) - 1]
        p95_repo = repo[int(0.95 * len(repo)) - 1]
        capacity = {
            str(fixed): (MAIN_SESSION_TARGET_TOKENS - fixed
                         - SPOT_CHECK_RESERVE_TOKENS) // p95_repo
            for fixed in FIXED_OVERHEAD_SCENARIOS}
        envelopes = [repair_dispatch(
            FAILURE_CYCLE[idx % len(FAILURE_CYCLE)],
            task_id=f"case_{idx:03d}", attempt=1,
            case_id=f"case_{idx:03d}")["envelope"]
            for idx in range(100)]
        envelope_tokens = sorted(
            repo_estimate_tokens(json.dumps(e, sort_keys=True))
            for e in envelopes)
        report = {
            "sample_receipts": len(samples),
            "summary_tokens_chars4": {
                "median": statistics.median(chars4),
                "p95": p95, "max": chars4[-1]},
            "summary_tokens_repo_estimate": {
                "median": statistics.median(repo),
                "p95": repo[int(0.95 * len(repo)) - 1],
                "max": repo[-1]},
            "scenarios_chars4": scenarios,
            "scenarios_repo_estimate": scenarios_repo,
            "repair_envelope_tokens_repo_estimate": {
                "median": statistics.median(envelope_tokens),
                "max": envelope_tokens[-1]},
            "active_case_capacity_at_32k_repo_p95": capacity,
            "worst_case_summary_tokens": {
                "chars4": summary_tokens(worst_case_receipt()),
                "repo_estimate": repo_estimate_tokens(
                    render_receipt_summary(worst_case_receipt()))},
            "spot_check_reserve_tokens": SPOT_CHECK_RESERVE_TOKENS,
        }
        print("M0_BUDGET_MEASUREMENT " + json.dumps(report))
        self.assertLessEqual(p95, MAX_TYPICAL_SUMMARY_TOKENS)
        # 100 cases x 3 rounds, retain-all, cannot fit 32K even
        # with zero fixed overhead: sinking is a requirement,
        # not an optimization (report conclusion rests on this).
        hundred = [s for s in scenarios if s["cases"] == 100
                   and s["repair_rounds"] == 3][0]
        self.assertGreater(hundred["retain_all_tokens"],
                           MAIN_SESSION_TARGET_TOKENS)
        self.assertLess(hundred["latest_only_tokens"],
                        MAIN_SESSION_TARGET_TOKENS)


if __name__ == "__main__":
    unittest.main()
