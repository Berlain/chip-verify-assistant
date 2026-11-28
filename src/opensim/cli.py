"""CLI for the opensim prototype: compile, run, autotb, regress, autofix, wave extract."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .autofix import run_autofix
from .autotb import generate_and_smoke
from .paths import (
    GOLDEN_TESTS,
    assert_not_default_memory,
    fixture_memory_path,
    repo_root,
)
from .regress import run_regress
from .run import OpensimError, compile_test, require_verilator, run_test, verilator_version
from .wave import extract_wave_text, ingest_wave_text, refuse_if_waveform


def _root() -> Path:
    return repo_root()


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dut", type=Path, default=None, help="DUT SystemVerilog path")
    p.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Build/out directory (default: sim/work)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opensim",
        description=(
            "Open-source Verilator prototype for a small I2C-like DUT. "
            "Not a replacement for VCS/Verdi, offline company deploy, or C2."
        ),
    )
    parser.add_argument("--version", action="store_true", help="print opensim and verilator versions")
    sub = parser.add_subparsers(dest="cmd")

    p_comp = sub.add_parser("compile", help="compile one test with Verilator")
    _add_common(p_comp)
    p_comp.add_argument("--test", default="test_addr_ack")
    p_comp.add_argument("--trace", action="store_true")

    p_run = sub.add_parser("run", help="compile and run one test; write a text log")
    _add_common(p_run)
    p_run.add_argument("--test", default="test_addr_ack")
    p_run.add_argument("--trace", action="store_true", help="enable VCD and extract a text window on failure")
    p_run.add_argument(
        "--extract-wave",
        action="store_true",
        help="extract wave text even if the test passes (implies --trace)",
    )

    p_tb = sub.add_parser("autotb", help="generate a smoke testbench and run it")
    _add_common(p_tb)
    p_tb.add_argument("--out", type=Path, default=None, help="directory for the generated TB")
    p_tb.add_argument(
        "--llm",
        action="store_true",
        help="try DashScope if DASHSCOPE_API_KEY is set; otherwise use the template",
    )
    p_tb.add_argument("--no-llm", action="store_true", help="force the deterministic template (default)")

    p_reg = sub.add_parser("regress", help="run the small golden test list")
    _add_common(p_reg)
    p_reg.add_argument("--test", action="append", dest="tests", default=None)
    p_reg.add_argument("--trace", action="store_true")
    p_reg.add_argument(
        "--memory",
        type=Path,
        default=None,
        help="fixture memory jsonl for failing logs (never the default verif_memory.jsonl)",
    )
    p_reg.add_argument(
        "--ingest-fails",
        action="store_true",
        help="write failing test logs into the fixture memory store with path+line citations",
    )

    p_fix = sub.add_parser("autofix", help="seeded-bug fail-then-pass loop")
    _add_common(p_fix)
    p_fix.add_argument("--test", default="test_addr_ack")
    p_fix.add_argument(
        "--repair",
        choices=("scripted", "llm"),
        default="scripted",
        help="scripted repair always works offline; llm falls back to scripted if the API is unavailable",
    )
    p_fix.add_argument("--trace", action="store_true", default=True)
    p_fix.add_argument("--no-trace", action="store_true")

    p_loop = sub.add_parser(
        "closed-loop",
        help="auto-TB, regress, pack cited failure context, model patch, re-run",
    )
    _add_common(p_loop)
    p_loop.add_argument("--llm", action="store_true", help="call DashScope when a key is configured (default if a key is present)")
    p_loop.add_argument("--no-llm", action="store_true", help="deterministic path; do not call the API")
    p_loop.add_argument(
        "--fallback-scripted",
        action="store_true",
        help="if the model output is unusable (or LLM is off), apply the scripted compare repair and record it as a fallback, not a model success",
    )
    p_loop.add_argument(
        "--artifacts",
        type=Path,
        default=None,
        help="artifact directory (default: notes/opensim-loop)",
    )
    p_loop.add_argument("--test", action="append", dest="tests", default=None)
    p_loop.add_argument(
        "--no-seed",
        action="store_true",
        help="do not invert the address compare in the working copy",
    )

    p_wx = sub.add_parser("wave-extract", help="extract a cited text window from a VCD")
    p_wx.add_argument("--vcd", type=Path, required=True)
    p_wx.add_argument("--out", type=Path, required=True)
    p_wx.add_argument("--fail-time", type=int, default=None)
    p_wx.add_argument("--log", type=Path, default=None)

    p_ing = sub.add_parser("ingest-wave-text", help="ingest a wave TEXT extract into a fixture memory store")
    p_ing.add_argument("--from-file", type=Path, required=True)
    p_ing.add_argument("--memory", type=Path, default=None)

    sub.add_parser("env", help="print tool versions and whether a DashScope key is configured (not the key)")
    return parser


def _print_env() -> int:
    from .llm import DEFAULT_MODEL, DEFAULT_URL, api_key_configured, resolve_model

    require_verilator()
    print(f"opensim {__version__}")
    print(verilator_version())
    print(f"DashScope model: {resolve_model()} (default {DEFAULT_MODEL}, overridable by DASHSCOPE_MODEL)")
    print(f"DashScope URL: {DEFAULT_URL}")
    print(f"DASHSCOPE_API_KEY configured: {'yes' if api_key_configured() else 'no'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version or args.cmd == "env" or args.cmd is None:
        if args.cmd is None and not args.version:
            parser.print_help()
            return 2
        try:
            return _print_env()
        except OpensimError as exc:
            print(exc, file=sys.stderr)
            return 1

    root = _root()
    try:
        if args.cmd == "compile":
            binary = compile_test(
                args.test,
                dut=args.dut,
                work_dir=args.work_dir,
                root=root,
                trace=args.trace,
            )
            print(f"compiled {args.test} -> {binary}")
            return 0

        if args.cmd == "run":
            extract = bool(args.extract_wave or args.trace)
            trace = bool(args.trace or args.extract_wave)
            result = run_test(
                args.test,
                dut=args.dut,
                work_dir=args.work_dir,
                root=root,
                trace=trace,
                extract_wave=extract,
            )
            print(result.log_text.rstrip())
            print(f"log: {result.log_path}")
            if result.vcd_path:
                print(f"vcd: {result.vcd_path} (raw wave; do not ingest)")
            if result.wave_text_path:
                print(f"wave_text: {result.wave_text_path}")
            print("PASS" if result.passed else "FAIL")
            return 0 if result.passed else 1

        if args.cmd == "autotb":
            use_llm = bool(args.llm) and not bool(args.no_llm)
            result, method, path = generate_and_smoke(
                dut=args.dut,
                out_dir=args.out,
                use_llm=use_llm,
                work_dir=args.work_dir,
                root=root,
            )
            print(f"generated {path} via {method}")
            print(result.log_text.rstrip())
            print("PASS" if result.passed else "FAIL")
            return 0 if result.passed else 1

        if args.cmd == "regress":
            memory = args.memory or fixture_memory_path(root)
            report = run_regress(
                tests=args.tests,
                dut=args.dut,
                work_dir=args.work_dir,
                root=root,
                trace=args.trace,
                memory=memory,
                ingest_fails=args.ingest_fails,
            )
            print(report.summary_text(), end="")
            return 0 if report.failed == 0 else 1

        if args.cmd == "autofix":
            report = run_autofix(
                test=args.test,
                repair=args.repair,
                work_dir=args.work_dir or (root / "sim" / "work" / "autofix"),
                root=root,
                trace=not args.no_trace,
            )
            print(report.summary_text(), end="")
            ok = (not report.before.passed) and report.after.passed
            return 0 if ok else 1

        if args.cmd == "closed-loop":
            from .closed_loop import run_closed_loop
            from .llm import api_key_configured

            if args.no_llm:
                use_llm = False
            elif args.llm:
                use_llm = True
            else:
                use_llm = api_key_configured()
            report = run_closed_loop(
                use_llm=use_llm,
                fallback_scripted=args.fallback_scripted,
                artifacts_dir=args.artifacts,
                work_dir=args.work_dir,
                tests=args.tests,
                root=root,
                seed=not args.no_seed,
            )
            print(report.summary_text(), end="")
            if report.fail_then_pass is True:
                return 0
            if report.fail_then_pass is False:
                return 1
            # Deterministic / no-failure paths: succeed if autotb and pack (when run) did not error.
            bad = [s for s in report.stages if s.status in {"error"}]
            return 1 if bad else 0

        if args.cmd == "wave-extract":
            extract_wave_text(
                args.vcd,
                args.out,
                fail_time=args.fail_time,
                log_path=args.log,
            )
            print(f"wrote {args.out}")
            return 0

        if args.cmd == "ingest-wave-text":
            refuse_if_waveform(args.from_file)
            memory = args.memory or fixture_memory_path(root)
            cites = ingest_wave_text(args.from_file, memory, root=root)
            print(json.dumps({"citations": cites}, ensure_ascii=False, indent=2))
            return 0

        parser.print_help()
        return 2
    except (OpensimError, ValueError, FileNotFoundError) as exc:
        print(f"opensim: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
