"""Simulation runner (debug-loop design section 3, step A1).

One registered case/test runs in an isolated work directory under
``data/simrun/`` (not version-controlled): sources are copied in, the
original tree is only read. Verilator, Icarus and cocotb (on Icarus)
share one request/result contract.

Verdict integrity (review H1): the pass/fail marker is produced by a
harness-injected wrapper in its ``final`` block and carries a per-run
nonce the model never sees; sources are scanned before compiling and
any marker string or non-whitelisted system task rejects the run.
Pass requires three-way agreement -- process exit code, scoreboard
result file, nonce marker. Any disagreement is ``error``, never a
guessed pass/fail.

Testbench contract (Verilator/Icarus): the registered top is a
testbench module exposing ``integer simrun_checks`` and
``integer simrun_errors``; it increments checks per assertion and
errors per failure, then ``$finish``. The wrapper instantiates it,
reads those counters hierarchically in ``final``, writes
``scoreboard.json`` and prints the nonce marker. cocotb tests are
ordinary cocotb test modules; the generated runner script derives the
scoreboard from cocotb's results.xml and prints the same marker.

The scan/whitelist is defence in depth, not a sandbox (review M3):
processes additionally run with a minimal environment, resource
limits, a process-group timeout kill and a log size cap. The runner
never executes model-supplied shell commands; argv is constructed
here from the registered spec only.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ingest.logs import ParsedEvent, ParsedLog, classify_parsed_log
from ingest.tasks import BudgetExhaustedError, TaskStore, failure_signature

from .patchstack import PatchError, PatchStack
from .registry import (
    RegisteredTest,
    SimError,
    SimRegistry,
    load_registry,
    resolve_under_root,
)

SIGNATURE_VERSION = "sigv1"
MARKER = "[SIMRUN]"
STATUSES = ("pass", "fail", "compile_error", "timeout", "tool_missing",
            "error", "budget_exhausted")
_REQUEST_FIELDS = {"case_id", "test_id", "timeout_s", "task_id"}
# System tasks a registered source may use (M3 whitelist). Anything
# else -- $system, $fopen/$fwrite file access, $value$plusargs,
# DPI-C imports -- rejects the run before compiling.
_ALLOWED_SYSTEM_TASKS = {
    "display", "displayh", "displayb", "displayo", "write", "writeh",
    "writeb", "writeo", "strobe", "monitor", "finish", "time",
    "realtime", "timeformat", "printtimescale", "dumpfile", "dumpvars",
    "dumpflush", "readmemh", "readmemb", "random", "urandom",
    "urandom_range", "clog2", "error", "warning", "fatal", "info",
    "sformatf", "swrite", "swriteh", "swriteb", "swriteo", "unsigned",
    "signed", "bits", "dimensions", "left", "right", "low", "high",
    "increment", "size", "isunknown", "countones", "countbits",
    "onehot", "onehot0", "ln", "log10", "exp", "sqrt", "pow", "floor",
    "ceil", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
    "hypot", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "itor",
    "rtoi", "realtobits", "bitstoreal", "shortrealtobits",
    "bitstoshortreal", "asserton", "assertoff", "assertkill",
}
_SYSTEM_TASK_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_INCLUDE_RE = re.compile(r'`include\s+"([^"]+)"')
_DPI_RE = re.compile(r'\bimport\s+"DPI', re.IGNORECASE)
_PY_FORBIDDEN_RE = re.compile(
    r"^\s*(?:import|from)\s+(subprocess|socket|urllib|requests|shutil)\b",
    re.MULTILINE)
_MARKER_RE = re.compile(
    r"\[SIMRUN\]\s+(PASS|FAIL)\s+nonce=([0-9a-f]+)\s+test=(\S+)")
_TOOL_REQUIREMENTS = {
    "verilator": "Verilator 5.x on PATH (Debian: apt install verilator)",
    "icarus": "Icarus Verilog 12 on PATH (Debian: apt install iverilog)",
    "cocotb": "cocotb 2.x importable by the MCP/CLI python plus Icarus "
              "Verilog on PATH",
}


@dataclass(frozen=True)
class SimRequest:
    """Model/harness-visible layer: select registered ids only (H2)."""

    case_id: str
    test_id: str
    timeout_s: float | None = None  # may only shrink the registered cap
    task_id: str | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "SimRequest":
        unknown = sorted(set(data) - _REQUEST_FIELDS)
        if unknown:
            raise SimError(
                f"sim_run: unknown field(s) {unknown}; only case_id, "
                "test_id, timeout_s and task_id are accepted -- top, "
                "test entry and defines come from the registry, never "
                "from the caller")
        return cls(
            case_id=str(data.get("case_id") or ""),
            test_id=str(data.get("test_id") or ""),
            timeout_s=data.get("timeout_s"),
            task_id=data.get("task_id") or None,
        )


@dataclass(frozen=True)
class ResolvedSimSpec:
    """Deterministic-code layer; the model cannot see or change it."""

    registered: RegisteredTest
    timeout_s: float


@dataclass
class SimResult:
    status: str
    case_id: str
    test_id: str
    tool: str
    run_id: str
    exit_code: int | None = None
    duration_s: float = 0.0
    tool_version: str = ""
    log_path: str = ""            # relative to the project root (M4)
    compile_log_path: str = ""
    scoreboard_path: str = ""
    wave_extract_path: str | None = None
    signature: str | None = None
    log_policy: str = "raw"
    log_truncated: bool = False
    log_excerpt: str = ""
    verdict: dict[str, Any] = field(default_factory=dict)
    parsed: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    budget: dict[str, Any] = field(default_factory=dict)
    patch: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "case_id": self.case_id,
            "test_id": self.test_id,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "run_id": self.run_id,
            "exit_code": self.exit_code,
            "duration_s": round(self.duration_s, 3),
            "log_path": self.log_path,
            "compile_log_path": self.compile_log_path,
            "scoreboard_path": self.scoreboard_path,
            "wave_extract_path": self.wave_extract_path,
            "signature": self.signature,
            "log_policy": self.log_policy,
            "log_truncated": self.log_truncated,
            "log_excerpt": self.log_excerpt,
            "verdict": self.verdict,
            "parsed": self.parsed,
            "error": self.error,
            "budget": self.budget,
            "patch": self.patch,
        }


def resolve_request(registry: SimRegistry, request: SimRequest) -> ResolvedSimSpec:
    registered = registry.tests.get((request.case_id, request.test_id))
    if registered is None:
        known = ", ".join(
            f"{case}/{test}" for case, test in sorted(registry.tests))
        raise SimError(
            f"unregistered sim case/test: {request.case_id!r}/"
            f"{request.test_id!r} (registered: {known}); register it in "
            "configs/regress.toml -- there is no default-test fallback")
    timeout = registered.timeout_cap_s
    if request.timeout_s is not None:
        if isinstance(request.timeout_s, bool) or not isinstance(
                request.timeout_s, (int, float)) or request.timeout_s <= 0:
            raise SimError(
                f"timeout_s must be a positive number, got "
                f"{request.timeout_s!r}")
        # The caller may only shrink the registered cap (H2).
        timeout = min(float(request.timeout_s), registered.timeout_cap_s)
    return ResolvedSimSpec(registered=registered, timeout_s=timeout)


def _tool_version(tool: str, environ: Mapping[str, str]) -> str:
    path = environ.get("PATH", os.environ.get("PATH", ""))
    try:
        if tool == "verilator":
            exe = shutil.which("verilator", path=path)
            if not exe:
                return ""
            out = subprocess.run([exe, "--version"], capture_output=True,
                                 text=True, timeout=10)
            return out.stdout.strip().splitlines()[0] if out.stdout else ""
        if tool == "icarus":
            exe = shutil.which("iverilog", path=path)
            if not exe or not shutil.which("vvp", path=path):
                return ""
            out = subprocess.run([exe, "-V"], capture_output=True,
                                 text=True, timeout=10)
            return out.stdout.strip().splitlines()[0] if out.stdout else ""
        if tool == "cocotb":
            import cocotb
            icarus = _tool_version("icarus", environ)
            if not icarus:
                return ""
            return f"cocotb {cocotb.__version__} on {icarus}"
    except Exception:
        return ""
    return ""


def doctor(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Tool presence/versions; missing tools are explicit, never hidden."""
    env = os.environ if environ is None else environ
    tools = {}
    for tool in ("verilator", "icarus", "cocotb"):
        version = _tool_version(tool, env)
        tools[tool] = {
            "available": bool(version),
            "version": version,
            "requirement": _TOOL_REQUIREMENTS[tool],
        }
    return {"tools": tools}


def scan_source(text: str, rel: str) -> None:
    """Pre-compile source scan (H1 marker + M3 system-task whitelist)."""
    if MARKER in text or "SIMRUN" in text:
        raise SimError(
            f"{rel}: contains the simrun verdict marker string; the "
            "marker is produced only by the harness wrapper (H1)")
    if _DPI_RE.search(text):
        raise SimError(f"{rel}: DPI-C imports are not allowed (M3)")
    if rel.endswith(".py"):
        match = _PY_FORBIDDEN_RE.search(text)
        if match:
            raise SimError(
                f"{rel}: importing {match.group(1)} in a cocotb test is "
                "not allowed (M3 defence in depth, not a sandbox)")
        return
    for match in _SYSTEM_TASK_RE.finditer(text):
        name = match.group(1)
        if name not in _ALLOWED_SYSTEM_TASKS:
            raise SimError(
                f"{rel}: system task ${name} is not on the simrun "
                "whitelist (M3); file/system access from RTL/TB is "
                "rejected before compiling")


def sanitize_log_text(text: str) -> str:
    """H7 sanitized log: no line numbers, source paths or assert text."""
    out = []
    for line in text.splitlines():
        line = re.sub(r"[A-Za-z0-9_./-]+\.(?:sv|svh|v|vh|py):\d+(?:-\d+)?",
                      "<src>", line)
        line = re.sub(r"(?:/[\w.-]+)+/", "<path>/", line)
        line = re.sub(r"\bline\s*:?\s*\d+\b", "line <n>", line,
                      flags=re.IGNORECASE)
        if re.search(r"\bassert(?:ion)?\b", line, re.IGNORECASE):
            line = re.sub(r"assert.*$", "assert <redacted>", line,
                          flags=re.IGNORECASE)
        out.append(line)
    return "\n".join(out)


def _normalize_key_error(text: str) -> str:
    """Strip run-to-run jitter before signing (H6)."""
    text = re.sub(r"nonce=[0-9a-f]+", "nonce=", text)
    text = re.sub(r"\bseed[= ]\d+", "seed=", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ps|ns|us|µs|ms|s)\b", "<t>", text)
    text = re.sub(r"\b(?:verilator|icarus verilog|cocotb)\s+v?[\d.]+",
                  "<tool>", text, flags=re.IGNORECASE)
    text = re.sub(r"@\s*\d+", "@", text)
    return text.strip()


def make_signature(*, tool: str, status: str, test_id: str,
                   parsed: ParsedLog | None, first_error: str) -> str | None:
    if status == "pass":
        return None
    if status == "timeout":
        return (f"{SIGNATURE_VERSION}:tool={tool}|class=timeout|"
                f"test={test_id}")
    klass = classify_parsed_log(parsed) if parsed is not None else None
    key = _normalize_key_error(first_error) or status
    path = ""
    if klass is not None and klass.source_citations:
        path = klass.source_citations[0]
    sig = failure_signature(
        tool=tool,
        failure_class=klass.to_record() if klass is not None else status,
        key_error=key,
        path=path or test_id,
    )
    return f"{SIGNATURE_VERSION}:{sig}"


def _parse_sim_log(text: str, *, tool: str, test_id: str,
                   status: str) -> tuple[ParsedLog, str]:
    events: list[ParsedEvent] = []
    first_error = ""
    for lineno, line in enumerate(text.splitlines(), 1):
        if re.search(r"\b(ERROR|FAIL|FATAL|assert(?:ion)? failed)\b", line):
            events.append(ParsedEvent(
                severity="error", line_no=lineno,
                message=line.strip()[:300]))
            if not first_error:
                first_error = line.strip()
    parsed = ParsedLog(
        kind=f"{tool}_sim", tool_name=tool, source_path=f"sim:{test_id}",
        line_count=len(text.splitlines()), test_name=test_id,
        status=status, summary=first_error[:300], events=events[:50],
        tags=["simrun", tool, status])
    return parsed, first_error


def _wrapper_sv(top: str, test: str, nonce: str) -> str:
    return f"""\
// Generated by simrun; do not edit. The verdict marker is produced
// here, in final, with a per-run nonce (debug-loop design H1).
module simrun_wrapper;
  {top} tb();
  integer fd;
  final begin
    fd = $fopen("scoreboard.json", "w");
    if (fd) begin
      $fdisplay(fd, "{{\\"checks\\": %0d, \\"errors\\": %0d}}",
                tb.simrun_checks, tb.simrun_errors);
      $fclose(fd);
    end
    if (tb.simrun_checks > 0 && tb.simrun_errors == 0)
      $display("[SIMRUN] PASS nonce={nonce} test={test}");
    else
      $display("[SIMRUN] FAIL nonce={nonce} test={test}");
  end
endmodule
"""


def _cocotb_runner_py(spec: RegisteredTest, nonce: str,
                      source_names: list[str], include_names: list[str],
                      python_dirs: list[str]) -> str:
    defines = [f"-D{name}={value}" for name, value in spec.defines.items()]
    return f'''\
# Generated by simrun; do not edit.
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

for _d in {python_dirs!r}:
    sys.path.insert(0, _d)

from cocotb_tools.runner import get_runner

runner = get_runner("icarus")
try:
    runner.build(
        sources=[Path(n) for n in {source_names!r}],
        hdl_toplevel={spec.top!r},
        build_dir="build",
        always=True,
        includes=[Path(n) for n in {include_names!r}],
        build_args={defines!r},
    )
except Exception as exc:  # compile phase
    print(f"SIMRUN-COCOTB compile_error: {{exc}}", flush=True)
    sys.exit(3)

runner.test(
    hdl_toplevel={spec.top!r},
    test_module={spec.test!r},
    build_dir="build",
    test_dir=".",
)
checks = errors = 0
results = Path("results.xml")
if results.is_file():
    for suite in ET.parse(results).getroot().iter("testsuite"):
        checks += int(suite.get("tests") or 0)
        errors += int(suite.get("failures") or 0) + int(suite.get("errors") or 0)
Path("scoreboard.json").write_text(
    json.dumps({{"checks": checks, "errors": errors}}), encoding="utf-8")
verdict = "PASS" if checks > 0 and errors == 0 else "FAIL"
print(f"[SIMRUN] {{verdict}} nonce={nonce} test={spec.test_id}", flush=True)
'''


def _run_process(cmd: list[str], *, cwd: Path, timeout_s: float,
                 log_path: Path, env: Mapping[str, str],
                 log_max_bytes: int) -> tuple[int | None, float, bool, bool]:
    """Run one phase; process-group kill on timeout; capped log file.

    Returns (exit_code, duration_s, timed_out, log_truncated).
    """
    started = time.monotonic()

    def _limits() -> None:  # in the child, after setsid
        os.setsid()
        try:
            import resource
            cpu = int(timeout_s) + 30
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
            resource.setrlimit(resource.RLIMIT_FSIZE,
                               (log_max_bytes * 4, log_max_bytes * 4))
            resource.setrlimit(resource.RLIMIT_NOFILE, (512, 512))
        except Exception:
            pass

    with open(log_path, "wb") as log_fh:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), env=dict(env), stdout=log_fh,
            stderr=subprocess.STDOUT, preexec_fn=_limits)
        timed_out = False
        try:
            exit_code: int | None = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            exit_code = proc.wait()
    duration = time.monotonic() - started
    truncated = False
    if log_path.stat().st_size > log_max_bytes:
        data = log_path.read_bytes()[:log_max_bytes]
        log_path.write_bytes(
            data + b"\n[simrun] log truncated at size cap\n")
        truncated = True
    return exit_code, duration, timed_out, truncated


def _read_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_bytes().decode("utf-8", errors="replace")


def run_sim(
    request: SimRequest,
    *,
    registry: SimRegistry,
    work_root: Path,
    task_store: TaskStore | None = None,
    environ: Mapping[str, str] | None = None,
    patch_stack: PatchStack | None = None,
    candidate_patch: Mapping[str, str] | None = None,
    patch_round: int = 0,
) -> SimResult:
    """Run one registered test. Registry/request errors raise SimError;
    run outcomes (including tool_missing/budget_exhausted) are results.
    """
    env_in = os.environ if environ is None else environ
    spec = resolve_request(registry, request)
    reg = spec.registered
    root = registry.root
    run_id = "run-" + secrets.token_hex(6)
    owner = request.task_id or "adhoc"
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", owner):
        raise SimError(f"invalid task_id: {request.task_id!r}")
    work_dir = Path(work_root).resolve() / owner / run_id / reg.test_id
    work_dir.mkdir(parents=True, exist_ok=False)

    def rel(path: Path) -> str:
        try:
            return str(path.resolve().relative_to(root))
        except ValueError:
            return path.name

    result = SimResult(
        status="error", case_id=reg.case_id, test_id=reg.test_id,
        tool=reg.tool, run_id=run_id, log_policy=reg.log_policy,
        log_path=rel(work_dir / "sim.log"),
        compile_log_path=rel(work_dir / "compile.log"),
        scoreboard_path=rel(work_dir / "scoreboard.json"))

    # H5/M1/A5: judge the task-level stop and reserve against the
    # single-round limits before running; the reservation writes sim
    # counters only, never rounds. Registry [limits] values override
    # the stop-config defaults inside reserve_sim; a stopped task or a
    # reached cap returns budget_exhausted with reason + stop summary.
    reservation: dict[str, Any] | None = None
    if request.task_id and task_store is not None:
        try:
            reservation = task_store.reserve_sim(
                request.task_id,
                reserve_seconds=spec.timeout_s * 2,
                sim_runs_per_round=registry.limits.sim_runs_per_round,
                sim_seconds_total=registry.limits.sim_seconds_total,
                tool_calls_per_round=registry.limits.tool_calls_per_round)
        except BudgetExhaustedError as exc:
            result.status = "budget_exhausted"
            result.error = str(exc)
            result.budget = exc.info
            return result

    # M5 patch atomicity (harness-side only; never in the model-facing
    # SimRequest): the work copy is rebuilt from clean baseline +
    # accepted stack. A candidate is validated/replayed on a throwaway
    # overlay first; failure discards the whole round with no sim
    # conclusion and the stack untouched. A candidate that runs and
    # passes is accepted into the stack; any other outcome discards it.
    overlay: dict[str, str] = {}
    baseline: dict[str, str] = {}
    allowed: set[str] = set()
    if patch_stack is not None or candidate_patch:
        for rel_src in reg.sources:
            if rel_src.endswith((".v", ".sv")) and \
                    not Path(rel_src).name.startswith("tb_"):
                allowed.add(rel_src)
                src_path = resolve_under_root(root, rel_src, "sources")
                if src_path.is_file():
                    baseline[rel_src] = src_path.read_text(
                        encoding="utf-8", errors="replace")
        stack = patch_stack or PatchStack(
            path=work_dir / "patch-stack.json")
        try:
            overlay = stack.try_candidate(
                candidate_patch or {}, baseline=baseline,
                allowed_paths=allowed) if candidate_patch \
                else stack.overlay()
        except PatchError as exc:
            result.status = "error"
            result.error = f"patch candidate discarded (M5): {exc}"
            result.patch = {"candidate": "discarded", **stack.summary()}
            (work_dir / "sim.log").write_text(result.error + "\n",
                                              encoding="utf-8")
            return result
        result.patch = {"candidate": "tentative" if candidate_patch
                        else "none", **stack.summary()}
    started = time.monotonic()
    try:
        _execute(spec, registry=registry, work_dir=work_dir, env_in=env_in,
                 result=result, overlay=overlay)
    finally:
        result.duration_s = time.monotonic() - started
        if reservation is not None and task_store is not None:
            task_store.settle_sim(
                request.task_id, reservation,
                duration_s=result.duration_s, status=result.status,
                signature=result.signature or "")
    if candidate_patch and patch_stack is not None:
        if result.status == "pass":
            entry = patch_stack.accept(
                candidate_patch, round_no=patch_round, baseline=baseline,
                allowed_paths=allowed, note=f"{reg.case_id}/{reg.test_id}")
            result.patch = {"candidate": "accepted",
                            "accepted_round": entry.round,
                            **patch_stack.summary()}
        else:
            result.patch = {"candidate": "discarded",
                            **patch_stack.summary()}
    return result


def _execute(spec: ResolvedSimSpec, *, registry: SimRegistry,
             work_dir: Path, env_in: Mapping[str, str],
             result: SimResult,
             overlay: Mapping[str, str] | None = None) -> None:
    reg = spec.registered
    root = registry.root
    nonce = secrets.token_hex(8)
    result.tool_version = _tool_version(reg.tool, env_in)
    if not result.tool_version:
        result.status = "tool_missing"
        result.error = (f"{reg.tool} is not available: "
                        f"{_TOOL_REQUIREMENTS[reg.tool]}; not downgrading "
                        "to another tool")
        (work_dir / "sim.log").write_text(result.error + "\n",
                                          encoding="utf-8")
        return

    # Copy registered sources into the isolated work directory (M2
    # path guards run on every source/include before copying).
    copied: list[str] = []
    python_dirs: list[str] = []
    try:
        for rel_src in reg.sources:
            src = resolve_under_root(root, rel_src, "sources")
            if not src.is_file():
                raise SimError(f"registered source not found: {rel_src}")
            text = (overlay or {}).get(rel_src) or src.read_text(
                encoding="utf-8", errors="replace")
            scan_source(text, rel_src)
            for inc in _INCLUDE_RE.findall(text):
                if inc.startswith("/") or ".." in inc.split("/"):
                    raise SimError(
                        f"{rel_src}: include escapes the work copy: {inc!r}")
            dest = work_dir / rel_src
            dest.parent.mkdir(parents=True, exist_ok=True)
            if overlay and rel_src in overlay:
                dest.write_text(text, encoding="utf-8")
            else:
                shutil.copyfile(src, dest)
            copied.append(rel_src)
            if rel_src.endswith(".py"):
                python_dirs.append(str(Path(rel_src).parent))
        include_names: list[str] = []
        for rel_inc in reg.include_dirs:
            inc_dir = resolve_under_root(root, rel_inc, "include_dirs")
            if not inc_dir.is_dir():
                raise SimError(f"registered include dir not found: {rel_inc}")
            for child in sorted(inc_dir.iterdir()):
                if child.is_file() and child.suffix in (".svh", ".vh"):
                    scan_source(child.read_text(encoding="utf-8",
                                                errors="replace"),
                                f"{rel_inc}/{child.name}")
                    dest = work_dir / rel_inc / child.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(child, dest)
            include_names.append(rel_inc)
    except SimError as exc:
        result.status = "error"
        result.error = str(exc)
        (work_dir / "sim.log").write_text(result.error + "\n",
                                          encoding="utf-8")
        return

    env = {
        "PATH": env_in.get("PATH", os.environ.get("PATH", "")),
        "HOME": str(work_dir),
        "TZ": env_in.get("TZ", "Asia/Shanghai"),
        "COCOTB_RANDOM_SEED": "1",
        "PYTHONHASHSEED": "0",
    }
    log_cap = registry.limits.log_max_bytes
    compile_log = work_dir / "compile.log"
    sim_log = work_dir / "sim.log"
    sv_sources = [s for s in copied if not s.endswith(".py")]
    define_args = [f"-D{name}={value}"
                   for name, value in reg.defines.items()]
    include_args = [f"-I{name}" for name in include_names]

    if reg.tool == "cocotb":
        script = work_dir / "simrun_cocotb.py"
        script.write_text(
            _cocotb_runner_py(reg, nonce, sv_sources, include_names,
                              python_dirs),
            encoding="utf-8")
        compile_log.write_text(
            "cocotb build+test run in one process; see sim.log\n",
            encoding="utf-8")
        exit_code, _dur, timed_out, truncated = _run_process(
            [sys.executable, script.name], cwd=work_dir,
            timeout_s=spec.timeout_s * 2, log_path=sim_log, env=env,
            log_max_bytes=log_cap)
        result.exit_code = exit_code
        result.log_truncated = truncated
        if timed_out:
            _finish_timeout(result, work_dir, nonce)
            return
        if exit_code == 3:
            _finish_compile_error(result, work_dir, nonce)
            return
        _finish_verdict(result, work_dir, nonce)
        return

    wrapper = work_dir / "simrun_wrapper.sv"
    wrapper.write_text(_wrapper_sv(reg.top, reg.test_id, nonce),
                       encoding="utf-8")
    if reg.tool == "verilator":
        exe = shutil.which("verilator", path=env["PATH"]) or "verilator"
        cmd = [exe, "--binary", "--timing", "-Wno-fatal",
               "--top-module", "simrun_wrapper",
               "-Mdir", "build", "-o", f"sim_{reg.test_id}"]
        if reg.trace:
            cmd.insert(2, "--trace")
        cmd += define_args + include_args + sv_sources + [wrapper.name]
        run_cmd = [str(work_dir / "build" / f"sim_{reg.test_id}")]
    else:  # icarus
        exe = shutil.which("iverilog", path=env["PATH"]) or "iverilog"
        cmd = [exe, "-g2012", "-s", "simrun_wrapper", "-o", "sim.vvp"]
        cmd += define_args + include_args + sv_sources + [wrapper.name]
        run_cmd = [shutil.which("vvp", path=env["PATH"]) or "vvp", "sim.vvp"]

    exit_code, _dur, timed_out, truncated = _run_process(
        cmd, cwd=work_dir, timeout_s=spec.timeout_s,
        log_path=compile_log, env=env, log_max_bytes=log_cap)
    result.log_truncated = truncated
    if timed_out:
        result.exit_code = exit_code
        sim_log.write_text("compile phase timed out\n", encoding="utf-8")
        _finish_timeout(result, work_dir, nonce, phase="compile")
        return
    if exit_code != 0:
        result.exit_code = exit_code
        sim_log.write_text("compile failed; see compile.log\n",
                           encoding="utf-8")
        _finish_compile_error(result, work_dir, nonce)
        return

    exit_code, _dur, timed_out, truncated = _run_process(
        run_cmd, cwd=work_dir, timeout_s=spec.timeout_s,
        log_path=sim_log, env=env, log_max_bytes=log_cap)
    result.exit_code = exit_code
    result.log_truncated = result.log_truncated or truncated
    if timed_out:
        _finish_timeout(result, work_dir, nonce)
        return
    _finish_verdict(result, work_dir, nonce)
    if reg.trace:
        _wave_extract(result, work_dir)


def _finish_timeout(result: SimResult, work_dir: Path, nonce: str,
                    phase: str = "sim") -> None:
    result.status = "timeout"
    result.error = f"{phase} phase timed out; process group killed"
    text = _read_text(work_dir / "sim.log")
    parsed, first = _parse_sim_log(text, tool=result.tool,
                                   test_id=result.test_id,
                                   status="timeout")
    result.parsed = _parsed_record(parsed)
    result.signature = make_signature(
        tool=result.tool, status="timeout", test_id=result.test_id,
        parsed=parsed, first_error=first)
    result.log_excerpt = _excerpt(text, result.log_policy)


def _finish_compile_error(result: SimResult, work_dir: Path,
                          nonce: str) -> None:
    result.status = "compile_error"
    text = _read_text(work_dir / "compile.log")
    if result.tool == "cocotb":
        text = _read_text(work_dir / "sim.log")
    parsed, first = _parse_sim_log(text, tool=result.tool,
                                   test_id=result.test_id,
                                   status="compile_error")
    if not first:
        first = next((line.strip() for line in text.splitlines()
                      if line.strip()), "compile error")
    result.parsed = _parsed_record(parsed)
    result.signature = make_signature(
        tool=result.tool, status="compile_error", test_id=result.test_id,
        parsed=parsed, first_error=first)
    result.log_excerpt = _excerpt(text, result.log_policy)
    result.error = first[:300]


def _finish_verdict(result: SimResult, work_dir: Path, nonce: str) -> None:
    """Three-way verdict: exit code + scoreboard + nonce marker (H1)."""
    text = _read_text(work_dir / "sim.log")
    markers = _MARKER_RE.findall(text)
    marker = None
    for verdict_word, marker_nonce, marker_test in markers:
        if marker_nonce == nonce and marker_test == result.test_id:
            marker = verdict_word.lower()
    forged = [m for m in markers if m[1] != nonce]
    scoreboard: dict[str, Any] | None = None
    sb_path = work_dir / "scoreboard.json"
    if sb_path.is_file():
        try:
            scoreboard = json.loads(sb_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            scoreboard = None
    result.verdict = {
        "marker": marker,
        "scoreboard": scoreboard,
        "exit_code": result.exit_code,
        "forged_markers": len(forged),
    }
    checks = int((scoreboard or {}).get("checks") or 0)
    errors = int((scoreboard or {}).get("errors") or 0)
    if forged:
        result.status = "error"
        result.error = ("verdict marker with a foreign nonce in the log; "
                        "treating the run as forged/error (H1)")
    elif marker == "pass" and scoreboard is not None and checks > 0 \
            and errors == 0 and result.exit_code == 0:
        result.status = "pass"
    elif marker == "fail" and scoreboard is not None and errors > 0:
        result.status = "fail"
    else:
        result.status = "error"
        result.error = (
            "verdict disagreement: marker="
            f"{marker} scoreboard={scoreboard} "
            f"exit_code={result.exit_code}; not guessing pass/fail (H1)")
    parsed, first = _parse_sim_log(text, tool=result.tool,
                                   test_id=result.test_id,
                                   status=result.status)
    result.parsed = _parsed_record(parsed)
    result.signature = make_signature(
        tool=result.tool, status=result.status, test_id=result.test_id,
        parsed=parsed, first_error=first)
    result.log_excerpt = _excerpt(text, result.log_policy)


def _parsed_record(parsed: ParsedLog) -> dict[str, Any]:
    klass = classify_parsed_log(parsed)
    return {
        "kind": parsed.kind,
        "tool": parsed.tool_name,
        "test_name": parsed.test_name,
        "status": parsed.status,
        "line_count": parsed.line_count,
        "events": [{"severity": e.severity, "line_no": e.line_no,
                    "message": e.message} for e in parsed.events[:20]],
        "failure_class": klass.to_record(),
    }


def _excerpt(text: str, log_policy: str, limit: int = 2000) -> str:
    if log_policy == "sanitized":
        text = sanitize_log_text(text)
    # The nonce is per-run secret material; never return it.
    text = re.sub(r"nonce=[0-9a-f]+", "nonce=<redacted>", text)
    return text[-limit:]


def _wave_extract(result: SimResult, work_dir: Path) -> None:
    vcd = work_dir / "trace.vcd"
    if not vcd.is_file():
        return
    try:
        from opensim.wave import extract_wave_text
        out = work_dir / "wave_extract.txt"
        extract_wave_text(vcd, out)
        result.wave_extract_path = out.name
    except Exception:
        result.wave_extract_path = None


def load_and_run(
    request: SimRequest,
    *,
    root: Path,
    registry_path: Path,
    work_root: Path,
    task_store: TaskStore | None = None,
    environ: Mapping[str, str] | None = None,
    patch_stack: PatchStack | None = None,
    candidate_patch: Mapping[str, str] | None = None,
    patch_round: int = 0,
) -> SimResult:
    registry = load_registry(registry_path, root)
    return run_sim(request, registry=registry, work_root=work_root,
                   task_store=task_store, environ=environ,
                   patch_stack=patch_stack,
                   candidate_patch=candidate_patch,
                   patch_round=patch_round)
