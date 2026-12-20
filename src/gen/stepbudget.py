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

Hard enforcement (metering/budget fix, B3e lessons): post-hoc
classification let a 600s wall cap run to 3016s and a 400k token cap
reach 813k, because nothing stopped work mid-step. Enforcement is
opt-in on the eval-harness side and never changes observe-only
defaults: ``run(..., hard=True)`` makes the heartbeat callback raise
at the cap, ``run_subprocess`` watchdog-kills the child's process
group on wall-cap or stale heartbeat, and ``TokenMeter`` raises at
the metering point when the budget basis reaches the cap. Cache-read
tokens are metered separately and excluded from the budget basis:
they were 91-94% of the harness ledger in B3e/L2L3, so a total-token
cap mostly rationed cache hits, not work. The full split is always
recorded for audit; billing remains the provider bill's business.
"""
from __future__ import annotations

import hashlib
import os
import signal
import subprocess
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


class StepBudgetExceeded(Exception):
    """Raised at a heartbeat/metering point when a hard cap is hit.

    ``dead`` distinguishes stale-heartbeat (no beat within the stale
    threshold) from slow-over-wall-cap, mirroring StepRecord.
    """

    def __init__(self, detail: str, *, dead: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.dead = dead


class TokenBudgetExceeded(Exception):
    """Budget-basis tokens reached the hard cap at a metering point."""


@dataclass
class TokenMeter:
    """Split token metering with a deterministic hard cap.

    Cache read is recorded but excluded from ``budget_basis``;
    input/output/cache-write count. ``add`` raises
    TokenBudgetExceeded the moment the basis reaches ``cap`` (when
    set), so the harness stops deterministically instead of
    discovering the overrun at a round boundary. The counters keep
    the overrunning increment: the record shows what was spent.
    """

    cap: int | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __post_init__(self) -> None:
        if self.cap is not None and self.cap <= 0:
            raise LoopError("token cap must be positive")

    @property
    def total_tokens(self) -> int:
        return (self.input_tokens + self.output_tokens
                + self.cache_read_tokens + self.cache_write_tokens)

    @property
    def budget_basis(self) -> int:
        return (self.input_tokens + self.output_tokens
                + self.cache_write_tokens)

    def add(self, *, input_tokens: int = 0, output_tokens: int = 0,
            cache_read_tokens: int = 0,
            cache_write_tokens: int = 0) -> None:
        for name, value in (("input", input_tokens),
                            ("output", output_tokens),
                            ("cache_read", cache_read_tokens),
                            ("cache_write", cache_write_tokens)):
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 0:
                raise LoopError(
                    f"{name}_tokens must be a non-negative integer, "
                    f"got {value!r}")
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read_tokens
        self.cache_write_tokens += cache_write_tokens
        if self.cap is not None and self.budget_basis >= self.cap:
            raise TokenBudgetExceeded(
                f"budget-basis tokens {self.budget_basis} reached "
                f"hard cap {self.cap} (total {self.total_tokens}, "
                f"cache read {self.cache_read_tokens} excluded)")

    def record(self) -> dict[str, Any]:
        total = self.total_tokens
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "total_tokens": total,
            "budget_basis_tokens": self.budget_basis,
            "cache_read_share": (round(self.cache_read_tokens / total, 4)
                                 if total else 0.0),
            "cap": self.cap,
        }


@dataclass
class StepRecord:
    step: str
    status: str  # ok | runtime:step_timeout | runtime:output_budget
    detail: str = ""
    heartbeats: int = 0
    elapsed_seconds: float = 0.0
    output_tokens: int = 0
    dead: bool = False
    killed: bool = False
    returncode: int | None = None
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
                         tuple[int, Sequence[str]]],
            *, hard: bool = False) -> StepRecord:
        """Run a step; ``hard=True`` enforces caps at heartbeat points.

        Default (hard=False) is the legacy post-hoc classification:
        the callable runs to completion and the record classifies it.
        With hard=True the heartbeat callback raises
        StepBudgetExceeded as soon as the wall cap is passed or the
        gap since the previous beat exceeds the stale threshold, so
        a cooperative step stops at the cap instead of after it.
        A step that never heartbeats cannot be stopped in-process;
        use run_subprocess for uncooperative work.
        """
        if step not in GENERATION_STEPS:
            raise LoopError(f"unknown generation step {step!r}")
        start = self.clock()
        last_beat = [start]
        beats = [0]

        def heartbeat() -> None:
            now = self.clock()
            if hard:
                gap = now - last_beat[0]
                if gap > self.budget.heartbeat_stale_seconds:
                    raise StepBudgetExceeded(
                        f"no heartbeat for {gap:.0f}s (stale "
                        f"threshold "
                        f"{self.budget.heartbeat_stale_seconds:.0f}s); "
                        "step judged dead, not slow", dead=True)
                if now - start > self.budget.max_wall_seconds:
                    raise StepBudgetExceeded(
                        f"step ran {now - start:.0f}s over wall cap "
                        f"{self.budget.max_wall_seconds:.0f}s with "
                        "heartbeats alive; step judged slow")
            beats[0] += 1
            last_beat[0] = now

        try:
            output_tokens, landed = fn(heartbeat)
        except StepBudgetExceeded as exc:
            rec = StepRecord(
                step=step, status="runtime:step_timeout",
                detail=exc.detail, heartbeats=beats[0],
                elapsed_seconds=self.clock() - start, dead=exc.dead)
            return rec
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


    def run_subprocess(self, step: str, argv: Sequence[str], *,
                       heartbeat_file: Path | None = None,
                       poll_seconds: float = 0.5,
                       kill_grace_seconds: float = 5.0,
                       cwd: Path | None = None) -> StepRecord:
        """Run a step as a subprocess under watchdog hard kill.

        The child runs in its own session/process group. The
        watchdog polls the monotonic clock: passing the wall cap, or
        (when ``heartbeat_file`` is given) the file's mtime going
        stale beyond the threshold, kills the whole group
        (SIGTERM, grace, SIGKILL) and records killed=True. Without
        a heartbeat file only the wall cap is enforced -- process
        liveness alone cannot distinguish slow from dead. Landed
        artifacts are the caller's to collect; a killed step's
        partial output is quarantined by gate_eligible=False.
        """
        if step not in GENERATION_STEPS:
            raise LoopError(f"unknown generation step {step!r}")
        if not argv:
            raise LoopError("run_subprocess requires a non-empty argv")
        start = self.clock()
        proc = subprocess.Popen(
            list(argv), cwd=str(cwd) if cwd else None,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        beats = 0
        last_beat_at = start
        last_mtime: float | None = None
        kill_reason = ""
        dead = False
        while True:
            rc = proc.poll()
            if rc is not None:
                break
            now = self.clock()
            if heartbeat_file is not None:
                try:
                    mtime = heartbeat_file.stat().st_mtime
                except OSError:
                    mtime = None
                if mtime is not None and mtime != last_mtime:
                    last_mtime = mtime
                    last_beat_at = now
                    beats += 1
                if now - last_beat_at \
                        > self.budget.heartbeat_stale_seconds:
                    kill_reason = (
                        f"no heartbeat for {now - last_beat_at:.0f}s "
                        f"(stale threshold "
                        f"{self.budget.heartbeat_stale_seconds:.0f}s); "
                        "step judged dead, not slow")
                    dead = True
            if not kill_reason and now - start \
                    > self.budget.max_wall_seconds:
                kill_reason = (
                    f"step ran {now - start:.0f}s over wall cap "
                    f"{self.budget.max_wall_seconds:.0f}s; "
                    "watchdog kill")
            if kill_reason:
                self._kill_group(proc, kill_grace_seconds)
                break
            time.sleep(poll_seconds)
        elapsed = self.clock() - start
        rec = StepRecord(step=step, status="ok", heartbeats=beats,
                         elapsed_seconds=elapsed, dead=dead,
                         returncode=proc.returncode)
        if kill_reason:
            rec.status = "runtime:step_timeout"
            rec.detail = kill_reason
            rec.killed = True
        elif proc.returncode not in (0, None):
            rec.status = "tool:error"
            rec.detail = f"step exited rc={proc.returncode}"
        return rec

    @staticmethod
    def _kill_group(proc: subprocess.Popen,
                    grace_seconds: float) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=grace_seconds)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()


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
