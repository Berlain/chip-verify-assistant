"""Simulation runner (debug-loop design section 3, step A1)."""

from .patchstack import PatchEntry, PatchError, PatchStack
from .registry import (
    RegisteredTest,
    SimError,
    SimLimits,
    SimRegistry,
    find_registry_path,
    load_registry,
)
from .runner import (
    ResolvedSimSpec,
    SimRequest,
    SimResult,
    doctor,
    load_and_run,
    resolve_request,
    run_sim,
    sanitize_log_text,
    scan_source,
)

__all__ = [
    "RegisteredTest",
    "ResolvedSimSpec",
    "SimError",
    "SimLimits",
    "SimRegistry",
    "SimRequest",
    "SimResult",
    "doctor",
    "find_registry_path",
    "load_and_run",
    "load_registry",
    "PatchEntry",
    "PatchError",
    "PatchStack",
    "resolve_request",
    "run_sim",
    "sanitize_log_text",
    "scan_source",
]
