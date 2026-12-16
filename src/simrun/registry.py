"""Registered sim cases (debug-loop design section 3.1, review H2).

The model/harness-visible request only selects ``case_id``/``test_id``.
Everything that decides what actually runs -- tool, top, sources, test
entry, defines -- comes from this registry file (``configs/regress.toml``
by default, ``VERIF_SIMRUN_REGISTRY`` overrides), which is maintained by
humans. Unknown ids, unregistered combinations and raw top/test/defines
values are rejected, never cleaned up and accepted.

Registry shape::

    [limits]
    timeout_cap_s = 300          # hard cap for any single phase
    log_max_bytes = 1048576
    # sim_runs_per_round = 8     # optional single-round limits (H5)
    # sim_seconds_total = 1800

    [cases.counter]
    sources = ["examples/simrun/counter/rtl/counter.sv",
               "examples/simrun/counter/tb/tb_counter.sv"]
    include_dirs = ["examples/simrun/counter/tb"]
    allowed_defines = ["COUNTER_WIDTH"]

    [cases.counter.tests.verilator_smoke]
    tool = "verilator"           # verilator | icarus | cocotb
    top = "tb_counter"           # testbench top (cocotb: DUT top)
    test = "counter_smoke"       # test name (cocotb: python test module)
    timeout_cap_s = 60
    log_policy = "raw"           # raw | sanitized (H7)
    defines = { COUNTER_WIDTH = "8" }

Sources are paths relative to the project root. Absolute paths, ``..``
escapes, symlinks and hard links are rejected (review M2): the runner
copies sources into an isolated work directory and the original tree is
never written.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

ENV_REGISTRY = "VERIF_SIMRUN_REGISTRY"
TOOLS = ("verilator", "icarus", "cocotb")
LOG_POLICIES = ("raw", "sanitized")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_DEFINE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DEFINE_VALUE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")
# Macros that change functional semantics must never be switchable from
# the registry, let alone by the model (H2).
_DEFINE_DENYLIST = {
    "SYNTHESIS", "VERILATOR", "ICARUS", "COCOTB_SIM", "SIMULATION",
    "ASSERT_OFF", "NO_ASSERT", "DISABLE_ASSERT", "UVM_DISABLE_AUTO_ITEM_RECORDING",
}
_CASE_FIELDS = {"sources", "include_dirs", "allowed_defines", "description",
                "tests"}
_TEST_FIELDS = {"tool", "top", "test", "timeout_cap_s", "log_policy",
                "defines", "trace", "sources", "include_dirs"}
_LIMIT_FIELDS = {"timeout_cap_s", "log_max_bytes", "sim_runs_per_round",
                 "sim_seconds_total", "tool_calls_per_round"}


class SimError(ValueError):
    """Invalid sim request/registry; message names the problem."""


@dataclass(frozen=True)
class SimLimits:
    timeout_cap_s: float = 300.0
    log_max_bytes: int = 1_048_576
    sim_runs_per_round: int | None = None
    sim_seconds_total: float | None = None
    tool_calls_per_round: int | None = None


@dataclass(frozen=True)
class RegisteredTest:
    case_id: str
    test_id: str
    tool: str
    top: str
    test: str
    sources: tuple[str, ...]
    include_dirs: tuple[str, ...] = ()
    defines: Mapping[str, str] = field(default_factory=dict)
    timeout_cap_s: float = 120.0
    log_policy: str = "raw"
    trace: bool = False


@dataclass(frozen=True)
class SimRegistry:
    path: Path
    root: Path
    limits: SimLimits
    tests: Mapping[tuple[str, str], RegisteredTest]

    def case_ids(self) -> list[str]:
        return sorted({case for case, _ in self.tests})

    def test_ids(self, case_id: str) -> list[str]:
        return sorted(test for case, test in self.tests if case == case_id)


def _check_id(value: Any, field_name: str) -> str:
    text = str(value or "").strip()
    if not _ID_RE.match(text) or ".." in text:
        raise SimError(
            f"{field_name}: invalid id {value!r} (expected 1-64 chars of "
            "letters, digits, '.', '_' or '-', starting alphanumeric)")
    return text


def _rel_path(value: Any, field_name: str) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise SimError(f"{field_name}: path must be relative: {value!r}")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise SimError(
            f"{field_name}: path must not contain '', '.' or '..': {value!r}")
    return text


def resolve_under_root(root: Path, rel: str, field_name: str) -> Path:
    """Canonical path under root; symlinks/hard links rejected (M2)."""
    root = root.resolve()
    candidate = root / rel
    # Reject symlinked components anywhere below the root, not just the
    # leaf: a symlinked directory escapes the copy-isolation contract.
    probe = root
    for part in Path(rel).parts:
        probe = probe / part
        if probe.is_symlink():
            raise SimError(f"{field_name}: symlink not allowed: {rel}")
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise SimError(f"{field_name}: path escapes project root: {rel}")
    if resolved.is_file() and resolved.stat().st_nlink > 1:
        raise SimError(f"{field_name}: hard link not allowed: {rel}")
    return resolved


def _str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(
            isinstance(v, str) for v in value):
        raise SimError(f"{field_name}: expected a list of strings")
    return list(value)


def _positive_number(value: Any, field_name: str, *, integer: bool = False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SimError(f"{field_name}: expected a number, got {value!r}")
    if value <= 0:
        raise SimError(f"{field_name}: must be positive, got {value!r}")
    return int(value) if integer else float(value)


def _parse_limits(raw: Any, path: Path) -> SimLimits:
    if raw is None:
        return SimLimits()
    if not isinstance(raw, dict):
        raise SimError(f"{path}: [limits] must be a table")
    unknown = sorted(set(raw) - _LIMIT_FIELDS)
    if unknown:
        raise SimError(f"{path}: [limits] unknown field(s) {unknown}")
    kwargs: dict[str, Any] = {}
    if "timeout_cap_s" in raw:
        kwargs["timeout_cap_s"] = _positive_number(
            raw["timeout_cap_s"], f"{path}: limits.timeout_cap_s")
        if kwargs["timeout_cap_s"] > 3600:
            raise SimError(f"{path}: limits.timeout_cap_s above 3600 hard cap")
    if "log_max_bytes" in raw:
        kwargs["log_max_bytes"] = _positive_number(
            raw["log_max_bytes"], f"{path}: limits.log_max_bytes",
            integer=True)
    for name in ("sim_runs_per_round", "tool_calls_per_round"):
        if name in raw:
            kwargs[name] = _positive_number(
                raw[name], f"{path}: limits.{name}", integer=True)
    if "sim_seconds_total" in raw:
        kwargs["sim_seconds_total"] = _positive_number(
            raw["sim_seconds_total"], f"{path}: limits.sim_seconds_total")
    return SimLimits(**kwargs)


def _parse_defines(raw: Any, allowed: set[str], field_name: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise SimError(f"{field_name}: defines must be a table of strings")
    defines: dict[str, str] = {}
    for name, value in raw.items():
        if not _DEFINE_NAME_RE.match(str(name)):
            raise SimError(f"{field_name}: invalid define name {name!r}")
        if str(name).upper() in _DEFINE_DENYLIST:
            raise SimError(
                f"{field_name}: define {name} changes functional semantics "
                "and is never allowed")
        if name not in allowed:
            raise SimError(
                f"{field_name}: define {name} is not in the case "
                f"allowed_defines whitelist {sorted(allowed)}")
        text = str(value)
        if not _DEFINE_VALUE_RE.match(text):
            raise SimError(
                f"{field_name}: define {name} value {value!r} must be a "
                "plain token (letters/digits/'_'/'.'/'-')")
        defines[str(name)] = text
    return defines


def load_registry(path: Path | str, root: Path | str) -> SimRegistry:
    """Load and validate the registry; every problem names its field."""
    registry_path = Path(path)
    project_root = Path(root).resolve()
    if not registry_path.is_file():
        raise SimError(
            f"sim registry not found: {registry_path} (register cases in "
            "configs/regress.toml or set VERIF_SIMRUN_REGISTRY)")
    try:
        import tomllib
    except ModuleNotFoundError as exc:  # Python < 3.11
        raise SimError(
            "simrun registry needs tomllib (Python 3.11+); upgrade Python "
            "to use sim_run") from exc
    try:
        data = tomllib.loads(registry_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SimError(f"{registry_path}: invalid TOML ({exc})") from exc
    unknown_top = sorted(set(data) - {"limits", "cases"})
    if unknown_top:
        raise SimError(f"{registry_path}: unknown top-level field(s) "
                       f"{unknown_top}")
    limits = _parse_limits(data.get("limits"), registry_path)
    cases = data.get("cases")
    if not isinstance(cases, dict) or not cases:
        raise SimError(f"{registry_path}: [cases] table with at least one "
                       "case is required")
    tests: dict[tuple[str, str], RegisteredTest] = {}
    for case_id, case in cases.items():
        _check_id(case_id, f"{registry_path}: case id")
        if not isinstance(case, dict):
            raise SimError(f"{registry_path}: cases.{case_id} must be a table")
        unknown = sorted(set(case) - _CASE_FIELDS)
        if unknown:
            raise SimError(f"{registry_path}: cases.{case_id} unknown "
                           f"field(s) {unknown}")
        case_sources = [_rel_path(s, f"cases.{case_id}.sources")
                        for s in _str_list(case.get("sources"),
                                           f"cases.{case_id}.sources")]
        case_includes = [_rel_path(s, f"cases.{case_id}.include_dirs")
                         for s in _str_list(case.get("include_dirs"),
                                            f"cases.{case_id}.include_dirs")]
        allowed = set()
        for name in _str_list(case.get("allowed_defines"),
                              f"cases.{case_id}.allowed_defines"):
            if not _DEFINE_NAME_RE.match(name):
                raise SimError(f"cases.{case_id}.allowed_defines: invalid "
                               f"define name {name!r}")
            if name.upper() in _DEFINE_DENYLIST:
                raise SimError(f"cases.{case_id}.allowed_defines: {name} "
                               "changes functional semantics, never allowed")
            allowed.add(name)
        raw_tests = case.get("tests")
        if not isinstance(raw_tests, dict) or not raw_tests:
            raise SimError(f"{registry_path}: cases.{case_id}.tests table "
                           "with at least one test is required")
        for test_id, raw in raw_tests.items():
            _check_id(test_id, f"{registry_path}: test id")
            where = f"cases.{case_id}.tests.{test_id}"
            if not isinstance(raw, dict):
                raise SimError(f"{registry_path}: {where} must be a table")
            unknown = sorted(set(raw) - _TEST_FIELDS)
            if unknown:
                raise SimError(f"{registry_path}: {where} unknown field(s) "
                               f"{unknown}")
            tool = str(raw.get("tool") or "")
            if tool not in TOOLS:
                raise SimError(f"{where}.tool: expected one of {TOOLS}, "
                               f"got {tool!r}")
            top = str(raw.get("top") or "")
            if not _IDENT_RE.match(top):
                raise SimError(f"{where}.top: invalid module name {top!r}")
            test = str(raw.get("test") or test_id)
            if not _IDENT_RE.match(test):
                raise SimError(f"{where}.test: invalid test name {test!r}")
            sources = case_sources + [
                _rel_path(s, f"{where}.sources")
                for s in _str_list(raw.get("sources"), f"{where}.sources")]
            if not sources:
                raise SimError(f"{where}: no sources registered")
            if len(set(sources)) != len(sources):
                raise SimError(f"{where}: duplicate sources {sources}")
            includes = case_includes + [
                _rel_path(s, f"{where}.include_dirs")
                for s in _str_list(raw.get("include_dirs"),
                                   f"{where}.include_dirs")]
            timeout_cap = _positive_number(
                raw.get("timeout_cap_s", 120), f"{where}.timeout_cap_s")
            if timeout_cap > limits.timeout_cap_s:
                raise SimError(
                    f"{where}.timeout_cap_s {timeout_cap} exceeds "
                    f"limits.timeout_cap_s {limits.timeout_cap_s}")
            log_policy = str(raw.get("log_policy") or "raw")
            if log_policy not in LOG_POLICIES:
                raise SimError(f"{where}.log_policy: expected one of "
                               f"{LOG_POLICIES}, got {log_policy!r}")
            trace = raw.get("trace", False)
            if not isinstance(trace, bool):
                raise SimError(f"{where}.trace: expected true/false")
            tests[(case_id, test_id)] = RegisteredTest(
                case_id=case_id, test_id=test_id, tool=tool, top=top,
                test=test, sources=tuple(sources),
                include_dirs=tuple(includes),
                defines=_parse_defines(raw.get("defines"), allowed, where),
                timeout_cap_s=timeout_cap, log_policy=log_policy,
                trace=trace)
    return SimRegistry(path=registry_path.resolve(), root=project_root,
                       limits=limits, tests=tests)


def find_registry_path(root: Path, environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    explicit = env.get(ENV_REGISTRY, "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.is_absolute() else root / path
    return root / "configs" / "regress.toml"
