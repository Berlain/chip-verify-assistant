"""Persistent-session stage C1: complete actor authentication.

A0 (actor_binding) was the experiment-namespace minimum: whoever
could call issue() was trusted, tokens never expired, and a token
carried no capability scope. C1 closes those gaps for the
orchestration/MCP boundary:

- Principals are registered orchestration-side with a fixed
  (actor_kind, actor_id, channel). The model cannot register a
  principal or widen one: registration/authentication/issuance
  entry points are forbidden on the model tool surface
  (validate_model_tool_surface).
- Authentication is a channel assertion: the calling channel
  (harness/MCP transport, never model-generated text) proves
  possession of its channel secret by HMAC-signing
  (channel, session_id, actor_id, timestamp, nonce). Stale
  timestamps and replayed nonces are rejected. Only an
  authenticated assertion can mint a token, and the token's
  actor is copied from the registered principal, never from
  caller-supplied claims.
- Tokens are short-lived (expiry checked against an injectable
  clock), session- and channel-bound, revocable, stored only as
  hashes, and scoped: each ledger action requires a capability
  scope, and requested scopes must be a subset of the principal
  kind's ceiling (model/subagent ceiling is evidence+read, so a
  model token can never waive, change an owner, resolve by gate,
  or dispose triage even if issuance is asked to grant it).
- AuthenticatedLedger covers every mutating CaseLedger method
  (including exclude_hypothesis and triage escalate/dispose,
  which the A0 facade missed). Auth failures are counted by
  reason for metering; a rejected call changes no ledger state.

Boundary, stated plainly: channel secrets live orchestration-
side; if a deployment hands the secret (or a minted human token)
to the model process, authentication is void -- that is a
deployment property this module cannot enforce. Verdict
ownership is unchanged: authentication decides *who* is acting,
the ledger's dual closure paths decide *what* may close a case.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any, Callable, Mapping, Sequence

from .case_ledger import ACTOR_KINDS, CaseLedger, LedgerError

SCOPES = (
    "ledger:read", "ledger:evidence", "ledger:open",
    "ledger:owner", "ledger:waive", "ledger:resolve",
    "triage:escalate", "triage:dispose",
)

# Capability ceiling per actor kind. Issuance may narrow, never
# widen past this table.
SCOPE_CEILING = {
    "human": frozenset(SCOPES),
    "orchestration": frozenset({
        "ledger:read", "ledger:evidence", "ledger:open",
        "ledger:resolve", "triage:escalate", "triage:dispose"}),
    "deterministic_gate": frozenset({
        "ledger:read", "ledger:evidence", "ledger:resolve"}),
    "model": frozenset({"ledger:read", "ledger:evidence"}),
    "subagent": frozenset({"ledger:read", "ledger:evidence"}),
}

DEFAULT_TTL_S = 3600
MAX_TTL_S = 24 * 3600
ASSERTION_WINDOW_S = 300

# Entry points that must never appear on a model-facing tool
# surface: reaching any of them is reaching the trust root.
MODEL_FORBIDDEN_TOOLS = frozenset({
    "register_principal", "register_channel", "authenticate",
    "issue_token", "issue", "revoke_token", "revoke",
})


def _fail(field, code, message):
    raise LedgerError([{"field": field, "code": code,
                        "message": message}])


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _require_str(field, value):
    if not isinstance(value, str) or not value.strip():
        _fail(field, "empty", "required non-empty string")
    return value


def assertion_message(*, channel, session_id, actor_id,
                      timestamp, nonce) -> bytes:
    return "|".join(str(x) for x in (
        "actor-auth-v1", channel, session_id, actor_id,
        timestamp, nonce)).encode("utf-8")


def sign_assertion(secret: bytes, **fields) -> str:
    """Channel-side helper (harness/MCP transport signs; the
    model never holds the secret)."""
    return hmac.new(secret, assertion_message(**fields),
                    hashlib.sha256).hexdigest()


class ActorAuthenticator:
    """Principal registry + channel assertion + scoped tokens."""

    def __init__(self, namespace: str, *,
                 clock: Callable[[], float] = time.time):
        _require_str("namespace", namespace)
        self.namespace = namespace
        self._clock = clock
        self._channels: dict[str, bytes] = {}
        self._principals: dict[str, dict[str, str]] = {}
        self._tokens: dict[str, dict[str, Any]] = {}
        self._seen_nonces: dict[str, float] = {}
        self.auth_failures: dict[str, int] = {}

    # -- orchestration-side setup (never model tools) ----------
    def register_channel(self, channel: str, secret: bytes):
        _require_str("channel", channel)
        if not isinstance(secret, (bytes, bytearray)) \
                or len(secret) < 16:
            _fail("secret", "weak",
                  "channel secret must be >= 16 bytes")
        if channel in self._channels:
            _fail("channel", "duplicate",
                  "channel already registered; rotate explicitly")
        self._channels[channel] = bytes(secret)

    def register_principal(self, *, actor_kind, actor_id, channel):
        if actor_kind not in ACTOR_KINDS:
            _fail("actor_kind", "enum",
                  f"must be one of {ACTOR_KINDS}")
        _require_str("actor_id", actor_id)
        _require_str("channel", channel)
        if channel not in self._channels:
            _fail("channel", "unknown",
                  "principal channel is not registered")
        existing = self._principals.get(actor_id)
        if existing is not None and existing != {
                "actor_kind": actor_kind, "actor_id": actor_id,
                "channel": channel}:
            _fail("actor_id", "conflict",
                  "actor_id already registered with a different "
                  "kind/channel; re-registration cannot widen "
                  "or move a principal")
        self._principals[actor_id] = {
            "actor_kind": actor_kind, "actor_id": actor_id,
            "channel": channel}

    # -- authentication + issuance ------------------------------
    def _reject(self, field, code, message):
        self.auth_failures[code] = \
            self.auth_failures.get(code, 0) + 1
        _fail(field, code, message)

    def authenticate_and_issue(self, *, channel, session_id,
                               actor_id, timestamp, nonce,
                               signature, scopes=None,
                               ttl_s=DEFAULT_TTL_S) -> str:
        """Verify a channel assertion, mint a scoped token.

        The actor kind comes from the registry; there is no
        parameter by which the caller can claim a kind."""
        _require_str("channel", channel)
        _require_str("session_id", session_id)
        _require_str("actor_id", actor_id)
        _require_str("nonce", nonce)
        principal = self._principals.get(actor_id)
        if principal is None:
            self._reject("actor_id", "unknown_principal",
                         "actor is not registered")
        if principal["channel"] != channel:
            self._reject("channel", "channel_mismatch",
                         "principal is bound to a different "
                         "channel")
        secret = self._channels.get(channel)
        if secret is None:
            self._reject("channel", "unknown_channel",
                         "channel is not registered")
        now = self._clock()
        if not isinstance(timestamp, (int, float)) \
                or isinstance(timestamp, bool) \
                or abs(now - timestamp) > ASSERTION_WINDOW_S:
            self._reject("timestamp", "stale_assertion",
                         "assertion timestamp outside window")
        nonce_key = f"{channel}|{nonce}"
        # Prune nonces older than the window before replay check.
        self._seen_nonces = {
            k: v for k, v in self._seen_nonces.items()
            if now - v <= ASSERTION_WINDOW_S}
        if nonce_key in self._seen_nonces:
            self._reject("nonce", "replayed_assertion",
                         "assertion nonce already used")
        expected = sign_assertion(
            secret, channel=channel, session_id=session_id,
            actor_id=actor_id, timestamp=timestamp, nonce=nonce)
        if not isinstance(signature, str) or not hmac.compare_digest(
                expected, signature):
            self._reject("signature", "bad_signature",
                         "channel assertion signature invalid")
        self._seen_nonces[nonce_key] = now

        ceiling = SCOPE_CEILING[principal["actor_kind"]]
        if scopes is None:
            granted = ceiling
        else:
            requested = frozenset(scopes)
            unknown = requested - frozenset(SCOPES)
            if unknown:
                self._reject("scopes", "unknown_scope",
                             f"unknown scopes {sorted(unknown)}")
            if not requested <= ceiling:
                self._reject(
                    "scopes", "scope_escalation",
                    f"{principal['actor_kind']} ceiling is "
                    f"{sorted(ceiling)}; requested "
                    f"{sorted(requested - ceiling)} beyond it")
            granted = requested
        if not isinstance(ttl_s, (int, float)) \
                or isinstance(ttl_s, bool) \
                or not 0 < ttl_s <= MAX_TTL_S:
            self._reject("ttl_s", "range",
                         f"ttl_s must be within (0, {MAX_TTL_S}]")
        token = secrets.token_urlsafe(32)
        self._tokens[_hash(token)] = {
            "namespace": self.namespace,
            "session_id": session_id,
            "channel": channel,
            "actor_kind": principal["actor_kind"],
            "actor_id": actor_id,
            "scopes": granted,
            "issued_at": now,
            "expires_at": now + ttl_s,
        }
        return token

    def verify(self, token, *, session_id, required_scope,
               claimed_kind=None, claimed_id=None):
        if required_scope not in SCOPES:
            _fail("required_scope", "enum",
                  f"must be one of {SCOPES}")
        if not isinstance(token, str) or not token:
            self._reject("actor_token", "missing",
                         "an authenticated actor token is "
                         "required; actor_kind is never "
                         "self-declared")
        record = self._tokens.get(_hash(token))
        if record is None:
            self._reject("actor_token", "unknown",
                         "actor token not issued in this "
                         "namespace (or revoked)")
        if self._clock() >= record["expires_at"]:
            self._tokens.pop(_hash(token), None)
            self._reject("actor_token", "expired",
                         "actor token expired; re-authenticate")
        if not hmac.compare_digest(record["session_id"],
                                   session_id or ""):
            self._reject("session_id", "mismatch",
                         "actor token bound to another session")
        if required_scope not in record["scopes"]:
            self._reject(
                "scopes", "insufficient_scope",
                f"token for {record['actor_kind']} lacks "
                f"{required_scope}")
        if claimed_kind is not None \
                and claimed_kind != record["actor_kind"]:
            self._reject("actor_kind", "forged_claim",
                         "claimed actor_kind disagrees with "
                         "authenticated kind")
        if claimed_id is not None \
                and claimed_id != record["actor_id"]:
            self._reject("actor_id", "forged_claim",
                         "claimed actor_id disagrees with "
                         "authenticated actor")
        return {**record, "scopes": sorted(record["scopes"])}

    def revoke(self, token: str) -> bool:
        return self._tokens.pop(_hash(token), None) is not None

    def revoke_actor(self, actor_id: str) -> int:
        """Kill every live token of one principal (incident
        response); returns how many were revoked."""
        doomed = [h for h, r in self._tokens.items()
                  if r["actor_id"] == actor_id]
        for h in doomed:
            del self._tokens[h]
        return len(doomed)

    def metering(self):
        return {
            "namespace": self.namespace,
            "principals": len(self._principals),
            "channels": len(self._channels),
            "live_tokens": len(self._tokens),
            "auth_failures": dict(self.auth_failures),
            "auth_failure_total": sum(self.auth_failures.values()),
        }


def validate_model_tool_surface(tool_names: Sequence[str]):
    """Reject a model-facing tool list exposing trust-root
    entry points. Returns the list unchanged when clean."""
    exposed = sorted(set(tool_names) & MODEL_FORBIDDEN_TOOLS)
    if exposed:
        _fail("tool_surface", "trust_root_exposed",
              f"model tool surface must not expose {exposed}")
    return list(tool_names)


class AuthenticatedLedger:
    """CaseLedger facade: every mutation authenticated+scoped.

    Covers all mutating methods; read paths require ledger:read
    too (C1 tightens the A0 unbound reads -- case contents are
    evidence, not public)."""

    def __init__(self, ledger: CaseLedger,
                 authenticator: ActorAuthenticator):
        self._ledger = ledger
        self._auth = authenticator

    def _actor(self, token, session_id, scope, kwargs):
        claimed_kind = kwargs.pop("actor_kind", None)
        claimed_id = kwargs.pop("actor_id", None)
        record = self._auth.verify(
            token, session_id=session_id, required_scope=scope,
            claimed_kind=claimed_kind, claimed_id=claimed_id)
        return {"actor_kind": record["actor_kind"],
                "actor_id": record["actor_id"]}

    def open_case(self, case_id, failure_class, *, token,
                  session_id, **kwargs):
        return self._ledger.open_case(
            case_id, failure_class,
            **self._actor(token, session_id, "ledger:open",
                          kwargs), **kwargs)

    def record_attempt(self, case_id, action_text, *, token,
                       session_id, **kwargs):
        return self._ledger.record_attempt(
            case_id, action_text,
            **self._actor(token, session_id, "ledger:evidence",
                          kwargs), **kwargs)

    def exclude_hypothesis(self, case_id, hypothesis, *, token,
                           session_id, **kwargs):
        return self._ledger.exclude_hypothesis(
            case_id, hypothesis,
            **self._actor(token, session_id, "ledger:evidence",
                          kwargs), **kwargs)

    def add_evidence(self, case_id, evidence_ref, *, token,
                     session_id, **kwargs):
        return self._ledger.add_evidence(
            case_id, evidence_ref,
            **self._actor(token, session_id, "ledger:evidence",
                          kwargs), **kwargs)

    def attach_receipt(self, case_id, receipt, *, token,
                       session_id, **kwargs):
        return self._ledger.attach_receipt(
            case_id, receipt,
            **self._actor(token, session_id, "ledger:evidence",
                          kwargs), **kwargs)

    def record_advisory_disagreement(self, case_id, advisory,
                                     verdict_ref, *, token,
                                     session_id, **kwargs):
        return self._ledger.record_advisory_disagreement(
            case_id, advisory, verdict_ref,
            **self._actor(token, session_id, "ledger:evidence",
                          kwargs), **kwargs)

    def change_owner(self, case_id, item, new_owner, *, token,
                     session_id, **kwargs):
        return self._ledger.change_owner(
            case_id, item, new_owner,
            **self._actor(token, session_id, "ledger:owner",
                          kwargs), **kwargs)

    def resolve_by_gate(self, case_id, verdict_refs, *, token,
                        session_id, **kwargs):
        return self._ledger.resolve_by_gate(
            case_id, verdict_refs,
            **self._actor(token, session_id, "ledger:resolve",
                          kwargs), **kwargs)

    def waive_by_human(self, case_id, waiver, *, token,
                       session_id, **kwargs):
        actor = self._actor(token, session_id, "ledger:waive",
                            kwargs)
        if isinstance(waiver, Mapping) \
                and waiver.get("approver") != actor["actor_id"]:
            _fail("waiver.approver", "forged_claim",
                  "waiver approver must equal the authenticated "
                  "human")
        return self._ledger.waive_by_human(
            case_id, waiver, **actor, **kwargs)

    def escalate_triage(self, triage_id, *, token, session_id,
                        **kwargs):
        return self._ledger.escalate_triage(
            triage_id,
            **self._actor(token, session_id, "triage:escalate",
                          kwargs), **kwargs)

    def dispose_triage(self, triage_id, disposition, *, token,
                       session_id, **kwargs):
        return self._ledger.dispose_triage(
            triage_id, disposition,
            **self._actor(token, session_id, "triage:dispose",
                          kwargs), **kwargs)

    def get_case(self, case_id, *, token, session_id):
        self._actor(token, session_id, "ledger:read", {})
        return self._ledger.get_case(case_id)

    def main_session_view(self, *, token, session_id, **kwargs):
        self._actor(token, session_id, "ledger:read", {})
        return self._ledger.main_session_view(**kwargs)
