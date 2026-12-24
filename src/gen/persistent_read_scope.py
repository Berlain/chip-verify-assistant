"""Persistent-session A2b: main-session read-scope restriction.

O-3 from the persistent-session plan. A0 decomposition measured
main-session Read results at ~8.5% of non-thinking content
(11 reads, 26,762 chars), with no tool-surface enforcement of
the isolation boundary (P-4). This is the second A2 single-item
constraint, behind its own independent switch
(mode off/observe/enforce), never stacked with A1/A2a in the
ablation arms.

Policy (main session only; subagents legitimately read full
artifacts and are never restricted here):

- Artifact full reads (gen/<spec>/rtl|tb|assert/*.sv) are out of
  scope: the main session decides from gate summaries and
  evidence references, subagents hold the full text.
- Spec full reads (spec.md, specs/*.md) are out of scope; the
  spec reaches the main session by section reference.
- Subagent transcripts/conversations are out of scope at any
  size (isolation boundary, not a budget question).
- Bounded section reads (explicit limit <= MAX_SECTION_LINES)
  of spec/artifacts are allowed as定点取段 and metered.
- Paths escaping the workspace (../) are denied in enforce.
- Everything else (small notes, configs) is allowed.

Observe mode allows everything and reports would_block, per
plan section 3 (observe-only default, hard execution opt-in).
Metering follows plan section 5: read blocks / read attempts,
with bounded section reads counted separately so the fetch
increment stays visible.

Harness note: removing the Read tool via disallowedTools
would strip subagents too (A1 probe finding for Glob), so
harness enforcement must be per-actor (e.g. a PreToolUse hook
that can tell main from subagent) or it is not enforcement at
all. This module is the deterministic policy such a hook (or
an orchestration-owned read path) applies; it does not claim
any particular harness can distinguish actors.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

MODES = ("off", "observe", "enforce")
MAX_SECTION_LINES = 120

_ARTIFACT_RE = re.compile(
    r"(^|/)gen/[^/]+/(rtl|tb|assert)/[^/]+\.(sv|v|svh)$")
_SPEC_RE = re.compile(r"(^|/)(spec\.md|specs/[^/]+\.md)$")
_TRANSCRIPT_RE = re.compile(
    r"(^|/)(subagents/[^/]+\.jsonl|[^/]*transcript[^/]*)$")


class ReadScopeError(Exception):
    pass


def _check_mode(mode: str) -> str:
    if mode not in MODES:
        raise ReadScopeError(
            f"unknown read-scope mode {mode!r}, expected {MODES}")
    return mode


def classify_read(path: str, *, limit: int | None = None,
                  offset: int | None = None) -> dict:
    """Classify one main-session read attempt. Pure function;
    the decision field is the policy verdict before mode is
    applied (observe reports it as would_block)."""
    if not path or not isinstance(path, str):
        raise ReadScopeError("path required")
    normalized = str(PurePosixPath(path.replace("\\", "/")))
    bounded = limit is not None and 0 < limit <= MAX_SECTION_LINES
    if normalized.startswith("../") or "/../" in f"/{normalized}/":
        kind, reason = "outside_workspace", "path escapes workspace"
        allowed = False
    elif _TRANSCRIPT_RE.search(normalized):
        kind = "subagent_transcript"
        reason = "subagent conversations are outside main scope"
        allowed = False
    elif _ARTIFACT_RE.search(normalized):
        kind = "artifact"
        allowed = bounded
        reason = ("bounded section read" if bounded else
                  "artifact full text is subagent scope; use gate "
                  "summary / evidence reference or a bounded "
                  f"section read (limit<={MAX_SECTION_LINES})")
    elif _SPEC_RE.search(normalized):
        kind = "spec"
        allowed = bounded
        reason = ("bounded section read" if bounded else
                  "spec reaches the main session by section "
                  f"reference (limit<={MAX_SECTION_LINES})")
    else:
        kind, reason, allowed = "other", "in scope", True
    return {"path": path, "kind": kind, "bounded": bounded,
            "limit": limit, "offset": offset,
            "policy_allowed": allowed, "reason": reason}


class ReadScopePolicy:
    """Mode + metering wrapper. check() is the enforcement
    point: enforce denies out-of-scope main reads, observe
    allows and records would_block, off is identity metering
    only. Subagent reads always pass and are counted apart."""

    def __init__(self, mode: str = "observe") -> None:
        self.mode = _check_mode(mode)
        self.attempts = 0
        self.blocked = 0
        self.would_block = 0
        self.bounded_reads = 0
        self.subagent_reads = 0
        self.by_kind: dict[str, int] = {}
        self.block_reasons: list[dict] = []

    def check(self, path: str, *, actor: str = "main",
              limit: int | None = None,
              offset: int | None = None) -> dict:
        decision = classify_read(path, limit=limit, offset=offset)
        if actor != "main":
            self.subagent_reads += 1
            return {**decision, "actor": actor, "allowed": True,
                    "mode": self.mode,
                    "reason": "subagent scope unrestricted"}
        self.attempts += 1
        self.by_kind[decision["kind"]] = (
            self.by_kind.get(decision["kind"], 0) + 1)
        if decision["bounded"] and decision["kind"] in (
                "artifact", "spec"):
            self.bounded_reads += 1
        if decision["policy_allowed"] or self.mode == "off":
            allowed = True
        elif self.mode == "observe":
            allowed = True
            self.would_block += 1
        else:  # enforce
            allowed = False
            self.blocked += 1
            self.block_reasons.append(
                {"path": path, "kind": decision["kind"],
                 "reason": decision["reason"]})
        return {**decision, "actor": actor, "allowed": allowed,
                "mode": self.mode,
                "would_block": (not decision["policy_allowed"]
                                and self.mode == "observe")}

    def summary(self) -> dict:
        return {
            "mode": self.mode,
            "read_attempts_main": self.attempts,
            "read_blocked": self.blocked,
            "read_would_block": self.would_block,
            "block_rate": (round(self.blocked / self.attempts, 4)
                           if self.attempts else None),
            "bounded_section_reads": self.bounded_reads,
            "subagent_reads": self.subagent_reads,
            "by_kind": dict(sorted(self.by_kind.items())),
        }
