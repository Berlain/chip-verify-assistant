"""Compile and run one Verilator test, writing a text sim log."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .paths import repo_root, sim_dir, tb_path, top_module

PASS_RE = re.compile(r"\[OPENSIM\] PASS\s+(\S+)")
FAIL_RE = re.compile(r"\[OPENSIM\] FAIL\s+(\S+)")
ERROR_RE = re.compile(r"\[OPENSIM\] ERROR @ (\d+):")


class OpensimError(RuntimeError):
    pass


@dataclass
class SimResult:
    test: str
    passed: bool
    log_path: Path
    log_text: str
    vcd_path: Path | None = None
    wave_text_path: Path | None = None
    fail_time: int | None = None
    compile_cmd: list[str] = field(default_factory=list)
    run_cmd: list[str] = field(default_factory=list)
    returncode: int = 0
    build_dir: Path | None = None
    error_line: int | None = None  # 1-based line of first ERROR/FAIL in the log


def require_verilator() -> str:
    exe = shutil.which("verilator")
    if not exe:
        raise OpensimError(
            "verilator is not on PATH. Install it (Debian: sudo apt-get install -y "
            "verilator build-essential) and see docs/opensim.md."
        )
    return exe


def verilator_version() -> str:
    exe = require_verilator()
    out = subprocess.run([exe, "--version"], check=True, capture_output=True, text=True)
    return out.stdout.strip().splitlines()[0]


def _work_tree(work_dir: Path | None, root: Path | None = None) -> tuple[Path, Path]:
    root = root or repo_root()
    base = Path(work_dir) if work_dir else (sim_dir(root) / "work")
    build = base / "build"
    out = base / "out"
    build.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    return build, out


def compile_test(
    test: str,
    *,
    dut: Path | None = None,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
    extra_sv: list[Path] | None = None,
    tb: Path | None = None,
    top: str | None = None,
) -> Path:
    """Compile a testbench + DUT with Verilator --binary. Returns the sim binary."""
    root = root or repo_root()
    exe = require_verilator()
    top = top or top_module(test)
    tb = Path(tb) if tb else tb_path(test, root)
    dut = Path(dut) if dut else (root / "sim" / "rtl" / "i2c_lite_target.sv")
    if not tb.is_file():
        raise OpensimError(f"testbench not found: {tb}")
    if not dut.is_file():
        raise OpensimError(f"DUT not found: {dut}")

    build, _out = _work_tree(work_dir, root)
    build_dir = build / top
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)

    binary_name = f"sim_{top}"
    cmd = [
        exe,
        "--binary",
        "--timing",
        "-Wno-fatal",
        "--top-module",
        top,
        "-Mdir",
        str(build_dir),
        "-o",
        binary_name,
        "-I" + str(sim_dir(root) / "tb"),
        str(dut),
        str(tb),
    ]
    if trace:
        cmd.insert(2, "--trace")
    for extra in extra_sv or []:
        cmd.append(str(extra))

    proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True)
    if proc.returncode != 0:
        raise OpensimError(
            f"verilator compile failed for {test} (exit {proc.returncode}):\n"
            f"{proc.stderr[-4000:]}\n{proc.stdout[-2000:]}"
        )
    binary = build_dir / binary_name
    if not binary.is_file():
        raise OpensimError(f"verilator reported success but binary missing: {binary}")
    return binary


def parse_log(text: str) -> tuple[bool | None, int | None, int | None]:
    """Return (passed or None, fail_time or None, error_line or None)."""
    passed: bool | None = None
    fail_time: int | None = None
    error_line: int | None = None
    for i, line in enumerate(text.splitlines(), 1):
        if fail_time is None:
            m = ERROR_RE.search(line)
            if m:
                fail_time = int(m.group(1))
                if error_line is None:
                    error_line = i
        if FAIL_RE.search(line):
            passed = False
            if error_line is None:
                error_line = i
        if PASS_RE.search(line):
            if passed is not False:
                passed = True
    return passed, fail_time, error_line


def run_test(
    test: str,
    *,
    dut: Path | None = None,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
    extract_wave: bool = False,
    tb: Path | None = None,
    top: str | None = None,
    timeout: int = 60,
) -> SimResult:
    """Compile, run, write a text log, and optionally extract a wave text window."""
    root = root or repo_root()
    top = top or top_module(test)
    build, out = _work_tree(work_dir, root)
    out_dir = out / top
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    binary = compile_test(
        test, dut=dut, work_dir=work_dir, root=root, trace=trace, tb=tb, top=top
    )
    log_path = out_dir / "sim.log"
    cmd = [str(binary)]
    proc = subprocess.run(
        cmd,
        cwd=str(out_dir),
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "TZ": os.environ.get("TZ", "Asia/Shanghai")},
    )
    # Keep tool chatter but prefer sim $display lines.
    combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    log_path.write_text(combined, encoding="utf-8")

    passed, fail_time, error_line = parse_log(combined)
    if passed is None:
        passed = proc.returncode == 0 and "PASS" in combined

    vcd = out_dir / "trace.vcd"
    vcd_path = vcd if vcd.is_file() else None
    wave_text_path = None
    if extract_wave and vcd_path is not None:
        from .wave import extract_wave_text

        wave_text_path = out_dir / "wave_extract.txt"
        extract_wave_text(
            vcd_path,
            wave_text_path,
            fail_time=fail_time,
            log_path=log_path,
        )
    elif extract_wave and vcd_path is None:
        # Still write a note so the flow has a text artifact.
        wave_text_path = out_dir / "wave_extract.txt"
        wave_text_path.write_text(
            "WAVE TEXT EXTRACT — not a raw waveform\n"
            f"No VCD was produced for {test}. Compile with --trace and a testbench "
            "that calls $dumpfile/$dumpvars.\n",
            encoding="utf-8",
        )

    return SimResult(
        test=test,
        passed=bool(passed),
        log_path=log_path,
        log_text=combined,
        vcd_path=vcd_path,
        wave_text_path=wave_text_path,
        fail_time=fail_time,
        compile_cmd=[],
        run_cmd=cmd,
        returncode=proc.returncode,
        build_dir=build / top,
        error_line=error_line,
    )


def run_test_simrun(test: str, *, root: Path | None = None,
                    task_id: str | None = None,
                    timeout: int = 60) -> SimResult:
    """M7 migration: run a golden opensim test through simrun.

    Same DUT/TB and [OPENSIM] log lines, but execution goes through
    the registered i2c_lite case (configs/regress.toml): isolated
    work copy, nonce three-way verdict, failure signature and task
    accounting/stop discipline when task_id is given. The legacy
    direct-Verilator path (run_test) remains for DUT overrides used
    by autofix/closed-loop prototypes.
    """
    root = root or repo_root()
    from simrun import SimRequest, find_registry_path, load_and_run
    from ingest.tasks import TaskStore

    name = test if test.startswith("test_") else f"test_{test}"
    result = load_and_run(
        SimRequest(case_id="i2c_lite", test_id=name,
                   timeout_s=float(timeout), task_id=task_id),
        root=root, registry_path=find_registry_path(root),
        work_root=root / "data" / "simrun",
        task_store=TaskStore(root / "data" / "tasks") if task_id else None)
    log_path = root / result.log_path
    log_text = log_path.read_text(encoding="utf-8", errors="replace") \
        if log_path.is_file() else result.log_excerpt
    _passed, fail_time, error_line = parse_log(log_text)
    return SimResult(
        test=name, passed=result.status == "pass", log_path=log_path,
        log_text=log_text, fail_time=fail_time,
        returncode=result.exit_code or 0, error_line=error_line)
