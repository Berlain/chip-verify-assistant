"""Persistent-session A0: minimal actor identity binding.

Problem (plan P-8): case_ledger actor_kind is caller-declared, so
a model claiming actor_kind="human" could take the waiver path or
change a verdict owner. A0 minimal binding: the orchestration
layer (never the model) issues a per-session role token bound to
(session_id, actor_kind, actor_id, channel); the ledger facade
derives the actor from the token and rejects any caller-supplied
actor claim that disagrees. Tokens are stored only as SHA-256
hashes, are scoped to one experiment namespace, and can be
revoked. This is the experiment-namespace minimum, not the full
authenticated-caller binding of stage C1: whoever can call
issue() is trusted, so issue() must stay on the orchestration
side of the tool surface and never be exposed as a model tool.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any, Mapping

from .case_ledger import ACTOR_KINDS, CaseLedger, LedgerError


def _fail(field, code, message):
    raise LedgerError([{"field": field, "code": code,
                        "message": message}])


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ActorRegistry:
    """Issues and verifies session-bound actor tokens."""

    def __init__(self, namespace: str):
        if not namespace or not isinstance(namespace, str):
            _fail("namespace", "empty",
                  "experiment namespace is required")
        self.namespace = namespace
        self._by_hash: dict[str, dict[str, str]] = {}

    def issue(self, *, session_id: str, actor_kind: str,
              actor_id: str, channel: str) -> str:
        """Orchestration-side only: mint a token for one session."""
        if actor_kind not in ACTOR_KINDS:
            _fail("actor_kind", "enum",
                  f"must be one of {ACTOR_KINDS}")
        for field, value in (("session_id", session_id),
                             ("actor_id", actor_id),
                             ("channel", channel)):
            if not isinstance(value, str) or not value.strip():
                _fail(field, "empty", "required non-empty string")
        token = secrets.token_urlsafe(32)
        self._by_hash[_hash(token)] = {
            "namespace": self.namespace,
            "session_id": session_id,
            "actor_kind": actor_kind,
            "actor_id": actor_id,
            "channel": channel,
        }
        return token

    def verify(self, token: Any, *, session_id: str,
               claimed_kind: str | None = None,
               claimed_id: str | None = None) -> dict[str, str]:
        """Return the bound identity or raise LedgerError.

        A claimed actor that disagrees with the binding is a
        forgery attempt and is rejected, never silently corrected.
        """
        if not isinstance(token, str) or not token:
            _fail("actor_token", "missing",
                  "a session actor token is required; actor_kind "
                  "is derived from the binding, not self-declared")
        record = self._by_hash.get(_hash(token))
        if record is None:
            _fail("actor_token", "unknown",
                  "actor token not issued in this namespace")
        if not hmac.compare_digest(record["session_id"],
                                   session_id or ""):
            _fail("session_id", "mismatch",
                  "actor token is bound to a different session")
        if claimed_kind is not None \
                and claimed_kind != record["actor_kind"]:
            _fail("actor_kind", "forged_claim",
                  f"claimed actor_kind {claimed_kind!r} disagrees "
                  f"with bound kind {record['actor_kind']!r}")
        if claimed_id is not None \
                and claimed_id != record["actor_id"]:
            _fail("actor_id", "forged_claim",
                  "claimed actor_id disagrees with bound actor_id")
        return dict(record)

    def revoke(self, token: str) -> bool:
        return self._by_hash.pop(_hash(token), None) is not None


class BoundLedger:
    """CaseLedger facade: actor always derived from the token.

    Callers pass token + session_id; actor_kind/actor_id kwargs
    are accepted only as claims to be checked against the binding
    (so a model tool surface that still forwards self-declared
    fields fails closed on mismatch instead of being trusted).
    """

    def __init__(self, ledger: CaseLedger, registry: ActorRegistry):
        self._ledger = ledger
        self._registry = registry

    def _actor(self, token, session_id, kwargs):
        claimed_kind = kwargs.pop("actor_kind", None)
        claimed_id = kwargs.pop("actor_id", None)
        record = self._registry.verify(
            token, session_id=session_id,
            claimed_kind=claimed_kind, claimed_id=claimed_id)
        return {"actor_kind": record["actor_kind"],
                "actor_id": record["actor_id"]}

    def open_case(self, case_id, failure_class, *, token,
                  session_id, **kwargs):
        return self._ledger.open_case(
            case_id, failure_class,
            **self._actor(token, session_id, kwargs), **kwargs)

    def record_attempt(self, case_id, action_text, *, token,
                       session_id, **kwargs):
        return self._ledger.record_attempt(
            case_id, action_text,
            **self._actor(token, session_id, kwargs), **kwargs)

    def add_evidence(self, case_id, evidence_ref, *, token,
                     session_id, **kwargs):
        return self._ledger.add_evidence(
            case_id, evidence_ref,
            **self._actor(token, session_id, kwargs), **kwargs)

    def attach_receipt(self, case_id, receipt, *, token,
                       session_id, **kwargs):
        return self._ledger.attach_receipt(
            case_id, receipt,
            **self._actor(token, session_id, kwargs), **kwargs)

    def change_owner(self, case_id, item, new_owner, *, token,
                     session_id, **kwargs):
        return self._ledger.change_owner(
            case_id, item, new_owner,
            **self._actor(token, session_id, kwargs), **kwargs)

    def resolve_by_gate(self, case_id, verdict_refs, *, token,
                        session_id, **kwargs):
        return self._ledger.resolve_by_gate(
            case_id, verdict_refs,
            **self._actor(token, session_id, kwargs), **kwargs)

    def waive_by_human(self, case_id, waiver, *, token,
                       session_id, **kwargs):
        # The waiver approver must be the bound human, not a name
        # typed into the record by whoever holds the token.
        actor = self._actor(token, session_id, kwargs)
        if isinstance(waiver, Mapping) \
                and waiver.get("approver") != actor["actor_id"]:
            _fail("waiver.approver", "forged_claim",
                  "waiver approver must equal the bound actor_id")
        return self._ledger.waive_by_human(
            case_id, waiver, **actor, **kwargs)

    def record_advisory_disagreement(self, case_id, advisory, *,
                                     token, session_id, **kwargs):
        return self._ledger.record_advisory_disagreement(
            case_id, advisory,
            **self._actor(token, session_id, kwargs), **kwargs)

    # Read paths stay unbound: they cannot mint verdicts.
    def get_case(self, case_id):
        return self._ledger.get_case(case_id)

    def main_session_view(self, **kwargs):
        return self._ledger.main_session_view(**kwargs)
