"""B3c step-level budget, heartbeat and artifact-scoped landing.

Design: docs/design-gen-b3-design.md sections 7, 11 (B3c) and review
todos M8/M9/L6. Deterministic harness-side enforcement only, no model
calls. The harness caps are the sole authority (H6/F5); numeric values
are pilot-calibrated, defaults here are conservative placeholders.

Heartbeat clock (M8/L6): all elapsed-time math uses a monotonic clock
(time.monotonic by default, injectable for fault injection). Wall
clock is recorded only as an audit timestamp and never used for
timeout decisions, so NTP steps cannot extend or shorten a step.
A step is "slow" while heartbeats keep arriving within
heartbeat_stale_seconds; it is "dead" once no heartbeat arrives for
that long. Both slow-over-budget and dead classify as
runtime:step_timeout, with the distinction kept in the record.
Partial artifacts from a failed step are quarantined and must never
enter the gate (B3c acceptance).
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .loop import LoopError
from .strategy import GENERATION_STEPS

# artifact-scoped write scopes per generation step (M9): a step may
# only land files under its own scope; anything else is rejected at
# landing check, before the gate ever sees it.
STEP_SCOPES = {
    "sketch": ("sketch/",),
    "rtl": ("rtl/",),
    "tb": ("tb/",),
    "sva": ("assert/",),
}


@dataclass(frozen=True)
class StepBudget:
    max_output_tokens: int = 32768
    max_wall_seconds: float = 600.0
    heartbeat_interval_seconds: float = 30.0
    heartbeat_stale_seconds: float = 120.0

    def __post_init__(self) -> None:
        if self.max_output_tokens <= 0 or self.max_wall_seconds <= 0:
            raise LoopError("step budget caps must be positive")
        if not 0 < self.heartbeat_interval_seconds \
                < self.heartbeat_stale_seconds:
            raise LoopError(
                "heartbeat interval must be positive and below the "
                "stale threshold")


@dataclass
class StepRecord:
    step: str
    status: str  # ok | runtime:step_timeout | runtime:output_budget
    detail: str = ""
    heartbeats: int = 0
    elapsed_seconds: float = 0.0
    output_tokens: int = 0
    dead: bool = False
    landed: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)

    @property
    def gate_eligible(self) -> bool:
        """Partial artifacts never enter the gate (B3c acceptance)."""
        return self.status == "ok"


class StepRunner:
    """Run one generation step under budget + heartbeat enforcement.

    The step callable receives a heartbeat callback and returns
    (output_tokens, landed_relative_paths). Fault injection: tests
    pass a fake monotonic clock and callables that advance it without
    heartbeating (dead), heartbeat past the wall cap (slow), or
    report output over the token cap.
    """

    def __init__(self, budget: StepBudget | None = None, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.budget = budget or StepBudget()
        self.clock = clock

    def run(self, step: str,
            fn: Callable[[Callable[[], None]],
                         tuple[int, Sequence[str]]]) -> StepRecord:
        if step not in GENERATION_STEPS:
            raise LoopError(f"unknown generation step {step!r}")
        start = self.clock()
        last_beat = [start]
        beats = [0]

        def heartbeat() -> None:
            beats[0] += 1
            last_beat[0] = self.clock()

        output_tokens, landed = fn(heartbeat)
        end = self.clock()
        elapsed = end - start
        rec = StepRecord(step=step, status="ok", heartbeats=beats[0],
                         elapsed_seconds=elapsed,
                         output_tokens=output_tokens,
                         landed=list(landed))
        stale = end - last_beat[0]
        if output_tokens > self.budget.max_output_tokens:
            rec.status = "runtime:output_budget"
            rec.detail = (f"output {output_tokens} tokens exceeds "
                          f"per-step cap "
                          f"{self.budget.max_output_tokens}")
        elif stale > self.budget.heartbeat_stale_seconds:
            rec.status = "runtime:step_timeout"
            rec.dead = True
            rec.detail = (f"no heartbeat for {stale:.0f}s "
                          f"(stale threshold "
                          f"{self.budget.heartbeat_stale_seconds:.0f}s); "
                          "step judged dead, not slow")
        elif elapsed > self.budget.max_wall_seconds:
            rec.status = "runtime:step_timeout"
            rec.detail = (f"step ran {elapsed:.0f}s over wall cap "
                          f"{self.budget.max_wall_seconds:.0f}s with "
                          "heartbeats alive; step judged slow")
        if rec.status != "ok":
            rec.quarantined = rec.landed
            rec.landed = []
        return rec


def check_landing(step: str, root: Path,
                  landed: Sequence[str]) -> dict[str, str]:
    """M9 landing check: scope, existence, non-empty, content hash.

    Returns {relative_path: sha256}. Raises LoopError on any file
    outside the step scope, missing, or empty; such artifacts must
    not enter the gate.
    """
    if step not in STEP_SCOPES:
        raise LoopError(f"unknown generation step {step!r}")
    if not landed:
        raise LoopError(f"step {step} landed no artifacts")
    hashes: dict[str, str] = {}
    for rel in landed:
        if not any(rel.startswith(scope) for scope in STEP_SCOPES[step]):
            raise LoopError(
                f"step {step} landed {rel!r} outside its artifact "
                f"scope {STEP_SCOPES[step]}")
        path = root / rel
        if not path.is_file() or path.stat().st_size == 0:
            raise LoopError(f"landed artifact {rel!r} missing or empty")
        hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes
