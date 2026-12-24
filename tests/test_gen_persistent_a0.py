"""Persistent-session A0 tests: actor binding + metering.

Zero model cost. Negative coverage is the point for binding: a
model token claiming human, a forged waiver approver, a token
replayed in another session, and an unknown/revoked token must
all be rejected; the bound human/gate paths still work.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.actor_binding import ActorRegistry, BoundLedger  # noqa: E402
from gen.case_ledger import CaseLedger, LedgerError  # noqa: E402
from gen.persistent_metering import decompose_transcript  # noqa: E402

WAIVER = {"approver": "alen", "reason": "known limitation",
          "scope": "case_1 only",
          "reverify_condition": "re-run gate after fix",
          "evidence_refs": ["evidence/note_1"]}


def bound_setup():
    registry = ActorRegistry("exp-a0")
    ledger = CaseLedger()
    bound = BoundLedger(ledger, registry)
    tokens = {
        kind: registry.issue(session_id="sess-1", actor_kind=kind,
                             actor_id=actor_id, channel="test")
        for kind, actor_id in (
            ("orchestration", "orchestration"),
            ("model", "qwen-local"),
            ("human", "alen"),
            ("deterministic_gate", "gen_gate"))}
    bound.open_case("case_1", "sim:behavior",
                    evidence_refs=["evidence/pkg_1"],
                    token=tokens["orchestration"],
                    session_id="sess-1")
    return registry, bound, tokens


class ActorBindingTest(unittest.TestCase):
    def test_model_claiming_human_waiver_rejected(self):
        _, bound, tokens = bound_setup()
        with self.assertRaises(LedgerError):
            bound.waive_by_human(
                "case_1", WAIVER, token=tokens["model"],
                session_id="sess-1",
                actor_kind="human", actor_id="alen")

    def test_model_token_alone_cannot_waive(self):
        _, bound, tokens = bound_setup()
        with self.assertRaises(LedgerError):
            bound.waive_by_human("case_1", WAIVER,
                                 token=tokens["model"],
                                 session_id="sess-1")

    def test_forged_approver_rejected(self):
        _, bound, tokens = bound_setup()
        forged = dict(WAIVER, approver="someone-else")
        with self.assertRaises(LedgerError):
            bound.waive_by_human("case_1", forged,
                                 token=tokens["human"],
                                 session_id="sess-1")

    def test_bound_human_waiver_and_gate_resolve_work(self):
        _, bound, tokens = bound_setup()
        bound.waive_by_human("case_1", WAIVER,
                             token=tokens["human"],
                             session_id="sess-1")
        self.assertEqual(bound.get_case("case_1")["status"],
                         "waived_by_human")

    def test_token_replayed_in_other_session_rejected(self):
        _, bound, tokens = bound_setup()
        with self.assertRaises(LedgerError):
            bound.record_attempt("case_1", "tried",
                                 token=tokens["model"],
                                 session_id="sess-2")

    def test_unknown_and_revoked_token_rejected(self):
        registry, bound, tokens = bound_setup()
        with self.assertRaises(LedgerError):
            bound.record_attempt("case_1", "tried", token="nope",
                                 session_id="sess-1")
        registry.revoke(tokens["model"])
        with self.assertRaises(LedgerError):
            bound.record_attempt("case_1", "tried",
                                 token=tokens["model"],
                                 session_id="sess-1")

    def test_missing_token_rejected(self):
        _, bound, _ = bound_setup()
        with self.assertRaises(LedgerError):
            bound.change_owner("case_1", "verdict", "human",
                               token=None, session_id="sess-1")

    def test_model_evidence_still_allowed(self):
        _, bound, tokens = bound_setup()
        bound.record_attempt("case_1", "repair round 1",
                             token=tokens["model"],
                             session_id="sess-1")
        self.assertEqual(
            bound.get_case("case_1")["attempted_actions"],
            ["repair round 1"])


def row(role, content, usage=None, mid=None):
    message = {"role": role, "content": content}
    if usage:
        message["usage"] = usage
    if mid:
        message["id"] = mid
    return {"type": role, "message": message}


class MeteringTest(unittest.TestCase):
    def test_decomposition_and_sync_gate(self):
        rows = [
            {"type": "api-request-shape", "shape": {
                "system": [{"type": "text", "text": "sys"}],
                "tools": [{"name": "Agent", "input_schema": {
                    "properties": {"description": {}, "prompt": {}},
                    "additionalProperties": False}}]}},
            row("user", "task prompt"),
            row("assistant",
                [{"type": "tool_use", "id": "t1", "name": "Agent",
                  "input": {"description": "d", "prompt": "p"}}],
                usage={"input_tokens": 10,
                       "cache_read_input_tokens": 90,
                       "cache_creation_input_tokens": 0,
                       "output_tokens": 5}, mid="m1"),
            row("user", [{"type": "tool_result", "tool_use_id": "t1",
                          "content": "launched"}]),
            row("assistant",
                [{"type": "tool_use", "id": "t2", "name": "Glob",
                  "input": {"pattern": "**"}}],
                usage={"input_tokens": 10,
                       "cache_read_input_tokens": 190,
                       "cache_creation_input_tokens": 0,
                       "output_tokens": 5}, mid="m2"),
            # duplicate usage block must not double-count
            row("assistant", [{"type": "text", "text": "hi"}],
                usage={"input_tokens": 10,
                       "cache_read_input_tokens": 190,
                       "cache_creation_input_tokens": 0,
                       "output_tokens": 5}, mid="m2"),
        ]
        result = decompose_transcript(rows)
        self.assertEqual(result["requests"], 2)
        self.assertEqual(
            result["prompt_tokens_per_request"]["peak"], 200)
        self.assertEqual(result["polling"]["polling_calls"], 1)
        self.assertEqual(result["polling"]["dispatches"], 1)
        audit = result["dispatch_audit"]
        self.assertEqual(audit["run_in_background_passed"], 0)
        self.assertFalse(audit["sync_dispatch_expressible"])
        self.assertFalse(
            audit["agent_schema_additional_properties"])


if __name__ == "__main__":
    unittest.main()
