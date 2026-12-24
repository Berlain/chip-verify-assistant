"""Stage C1: complete actor authentication negative/positive."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gen.actor_auth import (ActorAuthenticator,
                            AuthenticatedLedger, sign_assertion,
                            validate_model_tool_surface)
from gen.case_ledger import CaseLedger, LedgerError

SECRET = b"harness-channel-secret-0123456789"
NOW = [1_800_000_000.0]
_counter = [0]


def make_auth():
    auth = ActorAuthenticator("exp-c1", clock=lambda: NOW[0])
    auth.register_channel("harness", SECRET)
    auth.register_principal(actor_kind="human", actor_id="alen",
                            channel="harness")
    auth.register_principal(actor_kind="model",
                            actor_id="main-model",
                            channel="harness")
    auth.register_principal(actor_kind="deterministic_gate",
                            actor_id="gen-gate", channel="harness")
    auth.register_principal(actor_kind="orchestration",
                            actor_id="harness", channel="harness")
    return auth


def issue(auth, actor_id, session="s1", scopes=None, ttl=3600,
          secret=SECRET, timestamp=None, nonce=None):
    _counter[0] += 1
    ts = NOW[0] if timestamp is None else timestamp
    nc = nonce or f"n{_counter[0]}"
    sig = sign_assertion(secret, channel="harness",
                         session_id=session, actor_id=actor_id,
                         timestamp=ts, nonce=nc)
    return auth.authenticate_and_issue(
        channel="harness", session_id=session, actor_id=actor_id,
        timestamp=ts, nonce=nc, signature=sig, scopes=scopes,
        ttl_s=ttl)


WAIVER = {"approver": "alen", "reason": "known flake",
          "scope": "case1", "reverify_condition": "rerun gate"}


class C1AuthTest(unittest.TestCase):
    def setUp(self):
        NOW[0] = 1_800_000_000.0
        self.auth = make_auth()
        self.ledger = CaseLedger()
        self.bound = AuthenticatedLedger(self.ledger, self.auth)
        orch = issue(self.auth, "harness")
        self.bound.open_case("case1", "sim:tb_compile",
                             token=orch, session_id="s1")

    def test_model_cannot_escalate_scope_at_issuance(self):
        with self.assertRaises(LedgerError):
            issue(self.auth, "main-model",
                  scopes=["ledger:waive"])

    def test_model_token_waive_owner_resolve_dispose_rejected(self):
        model = issue(self.auth, "main-model")
        for call in (
                lambda: self.bound.waive_by_human(
                    "case1", WAIVER, token=model, session_id="s1"),
                lambda: self.bound.change_owner(
                    "case1", "verdict", "model", token=model,
                    session_id="s1"),
                lambda: self.bound.resolve_by_gate(
                    "case1", ["gate/pass"], token=model,
                    session_id="s1"),
                lambda: self.bound.dispose_triage(
                    "triage_0001", "done", token=model,
                    session_id="s1"),
                lambda: self.bound.open_case(
                    "case2", "sim:tb_compile", token=model,
                    session_id="s1")):
            with self.assertRaises(LedgerError):
                call()
        self.assertEqual(
            self.ledger.get_case("case1")["status"], "open")

    def test_model_evidence_and_read_allowed(self):
        model = issue(self.auth, "main-model")
        self.bound.record_attempt("case1", "tried fix",
                                  token=model, session_id="s1")
        self.bound.exclude_hypothesis("case1", "not timing",
                                      token=model, session_id="s1")
        case = self.bound.get_case("case1", token=model,
                                   session_id="s1")
        self.assertEqual(case["attempted_actions"], ["tried fix"])

    def test_forged_claim_rejected_even_with_valid_token(self):
        model = issue(self.auth, "main-model")
        with self.assertRaises(LedgerError):
            self.bound.record_attempt(
                "case1", "x", token=model, session_id="s1",
                actor_kind="human", actor_id="alen")

    def test_human_waive_and_gate_resolve_paths(self):
        human = issue(self.auth, "alen")
        with self.assertRaises(LedgerError):  # approver mismatch
            self.bound.waive_by_human(
                "case1", {**WAIVER, "approver": "someone-else"},
                token=human, session_id="s1")
        self.bound.waive_by_human("case1", WAIVER, token=human,
                                  session_id="s1")
        self.assertEqual(self.ledger.get_case("case1")["status"],
                         "waived_by_human")
        orch = issue(self.auth, "harness")
        self.bound.open_case("case2", "sim:tb_compile",
                             token=orch, session_id="s1")
        gate = issue(self.auth, "gen-gate")
        self.bound.resolve_by_gate("case2", ["gate/pass"],
                                   token=gate, session_id="s1")
        self.assertEqual(self.ledger.get_case("case2")["status"],
                         "resolved_by_gate")

    def test_bad_signature_stale_replay_unknown_rejected(self):
        with self.assertRaises(LedgerError):
            issue(self.auth, "alen", secret=b"wrong-secret-0123456789")
        with self.assertRaises(LedgerError):
            issue(self.auth, "alen", timestamp=NOW[0] - 10_000)
        issue(self.auth, "alen", nonce="fixed-nonce")
        with self.assertRaises(LedgerError):
            issue(self.auth, "alen", nonce="fixed-nonce")
        with self.assertRaises(LedgerError):
            issue(self.auth, "ghost")
        failures = self.auth.metering()["auth_failures"]
        self.assertEqual(failures["bad_signature"], 1)
        self.assertEqual(failures["replayed_assertion"], 1)

    def test_expired_revoked_cross_session_rejected(self):
        model = issue(self.auth, "main-model", ttl=60)
        NOW[0] += 61
        with self.assertRaises(LedgerError):
            self.bound.record_attempt("case1", "x", token=model,
                                      session_id="s1")
        NOW[0] -= 61
        model2 = issue(self.auth, "main-model")
        with self.assertRaises(LedgerError):
            self.bound.record_attempt("case1", "x", token=model2,
                                      session_id="other-session")
        self.assertEqual(self.auth.revoke_actor("main-model"), 1)
        with self.assertRaises(LedgerError):
            self.bound.record_attempt("case1", "x", token=model2,
                                      session_id="s1")

    def test_narrowed_scope_token_cannot_do_more(self):
        human = issue(self.auth, "alen", scopes=["ledger:read"])
        with self.assertRaises(LedgerError):
            self.bound.waive_by_human("case1", WAIVER,
                                      token=human, session_id="s1")

    def test_principal_reregistration_cannot_widen(self):
        with self.assertRaises(LedgerError):
            self.auth.register_principal(
                actor_kind="human", actor_id="main-model",
                channel="harness")

    def test_model_tool_surface_guard(self):
        self.assertEqual(
            validate_model_tool_surface(
                ["gen_gate", "record_attempt"]),
            ["gen_gate", "record_attempt"])
        for bad in ("issue_token", "authenticate",
                    "register_principal"):
            with self.assertRaises(LedgerError):
                validate_model_tool_surface(["gen_gate", bad])

    def test_triage_dispose_requires_scope(self):
        model = issue(self.auth, "main-model")
        entry = self.bound.record_advisory_disagreement(
            "case1", "advisory says pass", "gate/fail",
            token=model, session_id="s1")
        with self.assertRaises(LedgerError):
            self.bound.dispose_triage(
                entry["triage_id"], "cleared", token=model,
                session_id="s1")
        human = issue(self.auth, "alen")
        disposed = self.bound.dispose_triage(
            entry["triage_id"], "verdict stands", token=human,
            session_id="s1")
        self.assertEqual(disposed["status"], "disposed")


if __name__ == "__main__":
    unittest.main()
