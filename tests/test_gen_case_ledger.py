"""M1 case-ledger tests (multi-agent design section 7/9, high-5).

Zero model cost: scripted cases only, no generation/gate/tools.
Covers the M1 acceptance line -- resolved requires gate verdict
refs, waived requires a complete human waiver record, model /
sub-agent owner/waiver/closure attempts are rejected, restart
recovers from the ledger -- plus the mechanized retention rule
(latest summary per case, closed cases sink, 32K measure-only)
and the same-signature orchestration-defect signal.
"""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.case_ledger import (  # noqa: E402
    DEFAULT_VERDICT_OWNER, MAX_ACTIVE_SUMMARIES, CaseLedger,
    LedgerError, ledger_errors,
)
from gen.envelope import EnvelopeError, make_receipt  # noqa: E402

HASH = "a" * 64
HUMAN = {"actor_kind": "human", "actor_id": "alen"}
MODEL = {"actor_kind": "model", "actor_id": "qwen-local"}
SUBAGENT = {"actor_kind": "subagent", "actor_id": "repair-1"}
GATE = {"actor_kind": "deterministic_gate", "actor_id": "gen_gate"}
ORCH = {"actor_kind": "orchestration", "actor_id": "orchestration"}


def receipt(attempt, conclusion="gate still failing"):
    return make_receipt(
        task_id="task_case_1", attempt=attempt,
        execution_status="done", conclusion=conclusion,
        artifacts=[{"path": "gen/case_1/rtl/case_1.sv",
                    "sha256": HASH, "authoritative": True}],
        verdict_refs=[f"verdict_gate_{attempt}"],
        failure_class="sim:behavior",
        open_items=["behavior mismatch unresolved"],
        metering={"wall_clock_s": 600, "peak_context": 146025,
                  "compactions": 0})


def waiver(**overrides):
    record = {"approver": "alen",
              "reason": "known tool limitation, tracked upstream",
              "scope": "case_1 lint width only",
              "reverify_condition": "re-run gate after tool upgrade",
              "evidence_refs": ["evidence/waiver_note_1"]}
    record.update(overrides)
    return record


def ledger_with_case(**kwargs):
    ledger = CaseLedger()
    ledger.open_case("case_1", "sim:behavior",
                     evidence_refs=["evidence/pkg_1"], **kwargs)
    return ledger


class OpenCaseTest(unittest.TestCase):
    def test_defaults_open_gate_owner(self):
        case = ledger_with_case().get_case("case_1")
        self.assertEqual(case["status"], "open")
        self.assertEqual(case["verdict_items"],
                         [{"item": "verdict",
                           "owner": DEFAULT_VERDICT_OWNER}])
        self.assertIsNone(case["resolution"])
        self.assertIsNone(case["waiver"])
        self.assertEqual([a["action"] for a in case["audit"]],
                         ["case_opened"])

    def test_named_verdict_items_default_owner(self):
        ledger = CaseLedger()
        case = ledger.open_case(
            "c", "lint:width",
            verdict_items=["lint", "sim", "kill"])
        self.assertEqual(
            {e["item"]: e["owner"] for e in case["verdict_items"]},
            {"lint": DEFAULT_VERDICT_OWNER,
             "sim": DEFAULT_VERDICT_OWNER,
             "kill": DEFAULT_VERDICT_OWNER})

    def test_non_default_owner_at_open_requires_human(self):
        ledger = CaseLedger()
        with self.assertRaises(LedgerError):
            ledger.open_case(
                "c", "lint:width",
                verdict_items=[{"item": "lint",
                                "owner": "review_agent"}],
                **MODEL)
        case = ledger.open_case(
            "c", "lint:width",
            verdict_items=[{"item": "lint", "owner": "alen"}],
            **HUMAN)
        self.assertEqual(case["verdict_items"][0]["owner"], "alen")

    def test_model_cannot_open_case(self):
        ledger = CaseLedger()
        for actor in (MODEL, SUBAGENT):
            with self.assertRaises(LedgerError):
                ledger.open_case("c", "sim:behavior", **actor)
        self.assertEqual(ledger.list_cases(), [])

    def test_duplicate_case_and_bad_failure_class_rejected(self):
        ledger = ledger_with_case()
        with self.assertRaises(LedgerError):
            ledger.open_case("case_1", "sim:behavior")
        with self.assertRaises(LedgerError):
            ledger.open_case("case_2", "not_a_failure_class")

    def test_absolute_path_and_oversize_rejected(self):
        ledger = CaseLedger()
        with self.assertRaises(LedgerError):
            ledger.open_case("c", "sim:behavior",
                             evidence_refs=["/home/user/log.txt"])
        with self.assertRaises(LedgerError):
            ledger.open_case("c", "sim:behavior",
                             evidence_refs=["../outside/log.txt"])
        with self.assertRaises(LedgerError):
            ledger.open_case("x" * 129, "sim:behavior")

    def test_returned_records_are_copies(self):
        ledger = ledger_with_case()
        case = ledger.get_case("case_1")
        case["status"] = "resolved_by_gate"
        case["audit"].clear()
        fresh = ledger.get_case("case_1")
        self.assertEqual(fresh["status"], "open")
        self.assertEqual(len(fresh["audit"]), 1)


class EvidenceAppendTest(unittest.TestCase):
    def test_model_may_append_evidence_not_verdict(self):
        ledger = ledger_with_case()
        ledger.record_attempt("case_1", "repair round 1", **SUBAGENT)
        ledger.exclude_hypothesis("case_1", "reset polarity",
                                  **MODEL)
        ledger.add_evidence("case_1", "evidence/pkg_2", **SUBAGENT)
        # Idempotent re-reference does not duplicate or audit.
        before = len(ledger.get_case("case_1")["audit"])
        ledger.add_evidence("case_1", "evidence/pkg_2", **SUBAGENT)
        case = ledger.get_case("case_1")
        self.assertEqual(case["attempted_actions"],
                         ["repair round 1"])
        self.assertEqual(case["excluded_hypotheses"],
                         ["reset polarity"])
        self.assertEqual(case["evidence_refs"],
                         ["evidence/pkg_1", "evidence/pkg_2"])
        self.assertEqual(len(case["audit"]), before)
        self.assertEqual(case["status"], "open")

    def test_local_path_in_free_text_rejected(self):
        ledger = ledger_with_case()
        with self.assertRaises(LedgerError):
            ledger.record_attempt(
                "case_1", "see /home/user/run/sim.log", **MODEL)

    def test_attach_receipt_keeps_only_latest_and_never_closes(self):
        ledger = ledger_with_case()
        for attempt in (1, 2, 3):
            ledger.attach_receipt("case_1", receipt(attempt),
                                  **SUBAGENT)
        case = ledger.get_case("case_1")
        self.assertEqual(case["latest_receipt"]["attempt"], 3)
        # Receipt carries verdict_refs, yet the case stays open:
        # closure is the explicit dual path only.
        self.assertEqual(case["status"], "open")

    def test_invalid_receipt_rejected(self):
        ledger = ledger_with_case()
        bad = receipt(1)
        bad["failure_class"] = "made_up"
        with self.assertRaises(EnvelopeError):
            ledger.attach_receipt("case_1", bad, **SUBAGENT)


class ClosureNegativeTest(unittest.TestCase):
    """M1 acceptance: model/sub-agent waiver, closure and owner
    changes are all rejected deterministically."""

    def test_model_and_subagent_cannot_resolve(self):
        for actor in (MODEL, SUBAGENT):
            ledger = ledger_with_case()
            with self.assertRaises(LedgerError) as ctx:
                ledger.resolve_by_gate(
                    "case_1", ["verdict_gate_1"], **actor)
            self.assertEqual(ctx.exception.errors[0]["code"],
                             "actor_forbidden")
            self.assertEqual(ledger.get_case("case_1")["status"],
                             "open")

    def test_model_and_subagent_cannot_waive(self):
        for actor in (MODEL, SUBAGENT, GATE, ORCH):
            ledger = ledger_with_case()
            with self.assertRaises(LedgerError):
                ledger.waive_by_human(
                    "case_1", waiver(approver=actor["actor_id"]),
                    **actor)
            self.assertEqual(ledger.get_case("case_1")["status"],
                             "open")

    def test_model_and_subagent_cannot_change_owner(self):
        for actor in (MODEL, SUBAGENT, GATE, ORCH):
            ledger = ledger_with_case()
            with self.assertRaises(LedgerError):
                ledger.change_owner("case_1", "verdict",
                                    "review_agent", **actor)
            case = ledger.get_case("case_1")
            self.assertEqual(case["verdict_items"][0]["owner"],
                             DEFAULT_VERDICT_OWNER)

    def test_human_cannot_resolve_without_gate_path(self):
        # A human closure without a gate verdict is the waiver
        # path; resolve_by_gate is gate/orchestration only.
        ledger = ledger_with_case()
        with self.assertRaises(LedgerError):
            ledger.resolve_by_gate("case_1", ["verdict_gate_1"],
                                   **HUMAN)


class ClosurePathTest(unittest.TestCase):
    def test_resolve_requires_nonempty_verdict_refs(self):
        ledger = ledger_with_case()
        for refs in ([], None, ["/abs/verdict"], [""]):
            with self.assertRaises(LedgerError):
                ledger.resolve_by_gate("case_1", refs, **GATE)
        self.assertEqual(ledger.get_case("case_1")["status"],
                         "open")

    def test_resolve_by_gate_and_orchestration(self):
        for actor in (GATE, ORCH):
            ledger = ledger_with_case()
            case = ledger.resolve_by_gate(
                "case_1", ["verdict_gate_9", "verdict_kill_9"],
                **actor)
            self.assertEqual(case["status"], "resolved_by_gate")
            self.assertEqual(case["resolution"]["verdict_refs"],
                             ["verdict_gate_9", "verdict_kill_9"])
            self.assertIsNone(case["waiver"])
            self.assertEqual(case["audit"][-1]["action"],
                             "resolved_by_gate")

    def test_waive_requires_complete_record(self):
        ledger = ledger_with_case()
        for broken in (waiver(reason=""), waiver(scope=""),
                       waiver(approver=""),
                       waiver(reverify_condition=None),
                       waiver(unknown_field="x")):
            with self.assertRaises(LedgerError):
                ledger.waive_by_human("case_1", broken, **HUMAN)
        self.assertEqual(ledger.get_case("case_1")["status"],
                         "open")

    def test_waive_expiry_alternative_and_approver_match(self):
        ledger = ledger_with_case()
        with self.assertRaises(LedgerError):
            ledger.waive_by_human(
                "case_1", waiver(approver="someone_else"), **HUMAN)
        case = ledger.waive_by_human(
            "case_1",
            waiver(reverify_condition=None,
                   expires_at="2027-01-31"),
            **HUMAN)
        self.assertEqual(case["status"], "waived_by_human")
        self.assertEqual(case["waiver"]["expires_at"],
                         "2027-01-31")
        self.assertIsNone(case["resolution"])

    def test_closed_case_is_immutable(self):
        ledger = ledger_with_case()
        ledger.resolve_by_gate("case_1", ["verdict_gate_1"], **GATE)
        for mutate in (
                lambda: ledger.record_attempt("case_1", "x",
                                              **MODEL),
                lambda: ledger.attach_receipt("case_1", receipt(2),
                                              **SUBAGENT),
                lambda: ledger.change_owner("case_1", "verdict",
                                            "alen", **HUMAN),
                lambda: ledger.resolve_by_gate(
                    "case_1", ["verdict_gate_2"], **GATE),
                lambda: ledger.waive_by_human("case_1", waiver(),
                                              **HUMAN)):
            with self.assertRaises(LedgerError):
                mutate()

    def test_owner_change_human_only_and_audited(self):
        ledger = ledger_with_case()
        case = ledger.change_owner("case_1", "verdict", "alen",
                                   reason="manual sign-off", **HUMAN)
        self.assertEqual(case["verdict_items"][0]["owner"], "alen")
        last = case["audit"][-1]
        self.assertEqual(last["action"], "owner_changed")
        self.assertIn("deterministic_gate -> alen", last["detail"])
        # Registering a new verdict item is the same guarded path.
        case = ledger.change_owner("case_1", "kill", "alen",
                                   **HUMAN)
        self.assertEqual(
            {e["item"]: e["owner"] for e in case["verdict_items"]},
            {"verdict": "alen", "kill": "alen"})


class TriageTest(unittest.TestCase):
    def test_disagreement_queued_verdict_stands(self):
        ledger = ledger_with_case()
        entry = ledger.record_advisory_disagreement(
            "case_1", "review agent says behavior is correct",
            "verdict_gate_1", **SUBAGENT)
        self.assertEqual(entry["status"], "pending")
        self.assertFalse(entry["escalated"])
        self.assertEqual(ledger.get_case("case_1")["status"],
                         "open")
        view = ledger.main_session_view()
        self.assertEqual(view["pending_triage_count"], 1)

    def test_model_cannot_dispose_or_escalate_own_disagreement(self):
        ledger = ledger_with_case()
        entry = ledger.record_advisory_disagreement(
            "case_1", "advisory", "verdict_gate_1", **MODEL)
        for actor in (MODEL, SUBAGENT, GATE):
            with self.assertRaises(LedgerError):
                ledger.dispose_triage(entry["triage_id"], "ignore",
                                      **actor)
            with self.assertRaises(LedgerError):
                ledger.escalate_triage(entry["triage_id"], **actor)
        self.assertEqual(ledger.list_triage()[0]["status"],
                         "pending")

    def test_escalate_then_dispose(self):
        ledger = ledger_with_case()
        entry = ledger.record_advisory_disagreement(
            "case_1", "advisory", "verdict_gate_1", **MODEL)
        entry = ledger.escalate_triage(entry["triage_id"],
                                       reason="repeat offender",
                                       **ORCH)
        self.assertTrue(entry["escalated"])
        self.assertEqual(entry["status"], "escalated")
        self.assertEqual(
            ledger.main_session_view()["escalated_triage_count"], 1)
        entry = ledger.dispose_triage(
            entry["triage_id"], "gate verdict confirmed correct",
            **HUMAN)
        self.assertEqual(entry["status"], "disposed")
        self.assertEqual(entry["disposed_by_id"], "alen")
        with self.assertRaises(LedgerError):
            ledger.dispose_triage(entry["triage_id"], "again",
                                  **HUMAN)
        actions = [a["action"]
                   for a in ledger.get_case("case_1")["audit"]]
        self.assertIn("advisory_disagreement", actions)
        self.assertIn("triage_escalated", actions)
        self.assertIn("triage_disposed", actions)


class RetentionTest(unittest.TestCase):
    def test_latest_summary_only_and_closed_sink(self):
        ledger = CaseLedger()
        for idx in range(3):
            ledger.open_case(f"case_{idx}", "sim:behavior")
            for attempt in (1, 2, 3):
                ledger.attach_receipt(f"case_{idx}",
                                      receipt(attempt), **SUBAGENT)
        ledger.resolve_by_gate("case_1", ["verdict_gate_3"], **GATE)
        ledger.waive_by_human("case_2", waiver(), **HUMAN)
        view = ledger.main_session_view()
        self.assertEqual(view["active_count"], 1)
        self.assertEqual(view["sunk_count"], 2)
        active = view["active"][0]
        self.assertEqual(active["case_id"], "case_0")
        # Only the latest (attempt 3) bounded summary is present.
        self.assertEqual(active["latest_summary"]["attempt"], 3)
        self.assertGreater(active["summary_tokens"], 0)

    def test_open_summary_list_bounded(self):
        ledger = CaseLedger()
        for idx in range(MAX_ACTIVE_SUMMARIES + 5):
            ledger.open_case(f"case_{idx:03d}", "sim:behavior")
        view = ledger.main_session_view()
        self.assertEqual(view["shown_count"], MAX_ACTIVE_SUMMARIES)
        self.assertEqual(view["truncated_count"], 5)
        self.assertEqual(view["active_count"],
                         MAX_ACTIVE_SUMMARIES + 5)
        with self.assertRaises(LedgerError):
            ledger.main_session_view(limit=0)

    def test_budget_metering_measure_only(self):
        ledger = CaseLedger()
        # Far beyond the 32K target in aggregate: metering must
        # report, never reject or truncate.
        for idx in range(400):
            ledger.open_case(f"case_{idx:03d}", "sim:behavior")
            ledger.attach_receipt(f"case_{idx:03d}", receipt(1),
                                  **SUBAGENT)
        metering = ledger.budget_metering()
        self.assertEqual(metering["active_cases"], 400)
        self.assertEqual(metering["enforcement"], "measure_only")
        self.assertEqual(metering["target_tokens"], 32 * 1024)
        self.assertGreater(metering["summary_tokens_total"], 0)
        self.assertEqual(metering["over_target"],
                         metering["summary_tokens_total"]
                         > metering["target_tokens"])
        # Rounds do not grow the per-case summary: latest only.
        before = metering["summary_tokens_total"]
        for attempt in (2, 3, 4):
            ledger.attach_receipt("case_000", receipt(attempt),
                                  **SUBAGENT)
        self.assertEqual(ledger.budget_metering()
                         ["summary_tokens_total"], before)


class SignatureSignalTest(unittest.TestCase):
    def test_same_signature_across_open_cases_signals(self):
        ledger = CaseLedger()
        ledger.open_case("a", "tb_quality:compile_error",
                         signature="tb_compile:missing_wrapper")
        ledger.open_case("b", "tb_quality:compile_error",
                         signature="tb_compile:missing_wrapper")
        ledger.open_case("c", "sim:behavior",
                         signature="sim:ack_timeout")
        ledger.open_case("d", "sim:behavior")  # no signature
        signals = ledger.orchestration_defect_signals()
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["signal"],
                         "orchestration_defect")
        self.assertEqual(signals[0]["case_ids"], ["a", "b"])

    def test_closed_cases_excluded_by_default(self):
        ledger = CaseLedger()
        for case_id in ("a", "b"):
            ledger.open_case(case_id, "sim:behavior",
                             signature="sim:ack_timeout")
        ledger.resolve_by_gate("a", ["verdict_gate_1"], **GATE)
        self.assertEqual(ledger.orchestration_defect_signals(), [])
        signals = ledger.orchestration_defect_signals(
            include_closed=True)
        self.assertEqual(len(signals), 1)


class PersistenceTest(unittest.TestCase):
    def _populated(self):
        ledger = ledger_with_case(signature="sim:ack_timeout")
        ledger.record_attempt("case_1", "repair round 1",
                              **SUBAGENT)
        ledger.attach_receipt("case_1", receipt(1), **SUBAGENT)
        ledger.record_advisory_disagreement(
            "case_1", "advisory", "verdict_gate_1", **MODEL)
        ledger.open_case("case_2", "lint:width")
        ledger.waive_by_human("case_2", waiver(), **HUMAN)
        return ledger

    def test_save_load_restart_recovery(self):
        ledger = self._populated()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ledger.json")
            ledger.save(path)
            restored = CaseLedger.load(path)
        self.assertEqual(restored.to_dict(), ledger.to_dict())
        # Recovery is functional, not just readable: audit seq and
        # triage ids continue without collision after restart.
        restored.record_attempt("case_1", "repair round 2",
                                **SUBAGENT)
        audit = restored.get_case("case_1")["audit"]
        self.assertEqual([a["seq"] for a in audit],
                         list(range(1, len(audit) + 1)))
        entry = restored.record_advisory_disagreement(
            "case_1", "again", "verdict_gate_2", **MODEL)
        self.assertEqual(entry["triage_id"], "triage_0002")
        self.assertEqual(restored.get_case("case_2")["status"],
                         "waived_by_human")

    def test_load_validation_rejects_tampered_documents(self):
        base = self._populated().to_dict()
        self.assertEqual(ledger_errors(base), [])

        def tampered(mutate):
            doc = copy.deepcopy(base)
            mutate(doc)
            return doc

        cases = [
            tampered(lambda d: d.update(schema_version=2)),
            tampered(lambda d: d.update(unknown_field=1)),
            tampered(lambda d: d["cases"].append(
                copy.deepcopy(d["cases"][0]))),  # duplicate id
            tampered(lambda d: d["cases"][0].update(
                status="resolved_by_gate")),  # no verdict_refs
            tampered(lambda d: d["cases"][1].update(waiver=None)),
            tampered(lambda d: d["cases"][0].update(
                evidence_refs=["/home/user/log"])),
            tampered(lambda d: d["cases"][0]["audit"][1].update(
                seq=99)),  # audit gap/rewrite
            tampered(lambda d: d["cases"][0].update(
                verdict_items=[])),  # no owner registered
            tampered(lambda d: d["triage"][0].update(
                case_id="ghost")),
            tampered(lambda d: d["triage"][0].update(
                status="disposed", disposition="x",
                disposed_by_kind="model", disposed_by_id="qwen")),
        ]
        for doc in cases:
            self.assertTrue(ledger_errors(doc))
            with self.assertRaises(LedgerError):
                CaseLedger.from_dict(doc)

    def test_load_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ledger.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            with self.assertRaises(LedgerError):
                CaseLedger.load(path)
            # Save leaves no tmp file behind.
            self._populated().save(path)
            self.assertEqual(os.listdir(tmp), ["ledger.json"])
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["schema_version"], 1)


class ExportTest(unittest.TestCase):
    def test_package_exports(self):
        import gen
        for name in ("CaseLedger", "LedgerError", "ledger_errors",
                     "case_errors"):
            self.assertIn(name, gen.__all__)
            self.assertTrue(hasattr(gen, name))


if __name__ == "__main__":
    unittest.main()
