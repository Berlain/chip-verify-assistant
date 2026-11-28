"""Closed loop: auto-TB, regress, pack citations, model patch, re-run.

Cloud model (default qwen3.8-27b on DashScope compatible-mode) stands in for
the local small model. Verilator stands in for the company debugger. This is
not offline local-qwen acceptance and not VCS/Verdi compatibility.

The model is given packed, cited text (logs, wave text, DUT slices). It is not
told about a seed hook. Patches are applied only on a working copy. Raw waves
never enter the pack or the prompt. If the model output is unusable, that is
recorded; a scripted fallback is used only when explicitly requested and is
never reported as a model success.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ingest.memory import reject_waveform
from ingest.pack import DEFAULT_INPUT_BUDGET

from .autotb import generate_testbench, parse_dut, render_template
from .failpack import pack_failure_context
from .llm import (
    DEFAULT_MODEL,
    LLMError,
    api_key_configured,
    chat,
    redact,
    resolve_model,
)
from .patchutil import PatchApplyResult, apply_model_patch
from .paths import dut_path, repo_root
from .regress import run_regress
from .run import OpensimError, SimResult, run_test

# Natural compare typo used only in the working copy (golden DUT is untouched).
_GOLDEN_COMPARE = "addr_match  = (shreg[7:1] == expect_addr);"
_BUGGY_COMPARE = "addr_match  = (shreg[7:1] != expect_addr);"


def seed_compare_bug(src: Path, dest: Path) -> Path:
    """Invert the address compare in a copy. Does not modify the golden DUT."""
    text = Path(src).read_text(encoding="utf-8")
    if _GOLDEN_COMPARE not in text:
        raise OpensimError(f"{src} does not contain the expected address-compare line")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text.replace(_GOLDEN_COMPARE, _BUGGY_COMPARE, 1), encoding="utf-8")
    return dest


def scripted_compare_repair(path: Path) -> bool:
    text = Path(path).read_text(encoding="utf-8")
    if _BUGGY_COMPARE not in text:
        return False
    Path(path).write_text(text.replace(_BUGGY_COMPARE, _GOLDEN_COMPARE, 1), encoding="utf-8")
    return True


@dataclass
class StageResult:
    name: str
    status: str  # pass | fail | skipped | unusable | error
    detail: str = ""
    artifacts: dict = field(default_factory=dict)
    model: str | None = None
    method: str | None = None


@dataclass
class ClosedLoopReport:
    stages: list[StageResult] = field(default_factory=list)
    artifacts_dir: Path | None = None
    model: str | None = None
    llm_invoked: bool = False
    fail_then_pass: bool | None = None
    summary_path: Path | None = None

    def stage(self, name: str) -> StageResult | None:
        for s in self.stages:
            if s.name == name:
                return s
        return None

    def summary_text(self) -> str:
        lines = [
            "OPENSIM CLOSED LOOP",
            f"  model: {self.model or '(none, deterministic path)'}",
            f"  llm_invoked: {self.llm_invoked}",
            f"  fail_then_pass: {self.fail_then_pass}",
            f"  artifacts: {self.artifacts_dir}",
        ]
        for s in self.stages:
            lines.append(f"  [{s.status}] {s.name}: {s.detail}")
        return "\n".join(lines) + "\n"


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact(text), encoding="utf-8")
    return path


def _cited_dut(path: Path, rel: str) -> str:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    out = [f"citation: {rel}:1-{len(lines)}", f"source_type: rtl", ""]
    for i, line in enumerate(lines, 1):
        out.append(f"{i:>4}| {line}")
    return "\n".join(out) + "\n"


def run_closed_loop(
    *,
    use_llm: bool | None = None,
    fallback_scripted: bool = False,
    artifacts_dir: Path | None = None,
    work_dir: Path | None = None,
    tests: list[str] | None = None,
    root: Path | None = None,
    input_budget: int = DEFAULT_INPUT_BUDGET,
    retrieved_budget: int = 20_000,
    seed: bool = True,
) -> ClosedLoopReport:
    root = root or repo_root()
    report = ClosedLoopReport()
    key_present = api_key_configured()
    if use_llm is None:
        use_llm = key_present
    if use_llm and not key_present:
        use_llm = False

    report.model = resolve_model() if use_llm else None
    artifacts = Path(artifacts_dir) if artifacts_dir else (root / "notes" / "opensim-loop")
    artifacts.mkdir(parents=True, exist_ok=True)
    report.artifacts_dir = artifacts

    work = Path(work_dir) if work_dir else (root / "sim" / "work" / "closed-loop")
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)

    golden = dut_path(root)

    # --- Stage 1: auto-TB against the golden (correct) DUT ---
    tb_dir = artifacts / "autotb"
    tb_path = tb_dir / "tb_generated_smoke.sv"
    autotb_method = "template"
    autotb_model = None
    autotb_error = None
    dut_info = parse_dut(golden)
    cited = _cited_dut(golden, "sim/rtl/i2c_lite_target.sv")
    prompt = (
        "Write a self-contained SystemVerilog testbench named tb_generated_smoke "
        "for this I2C-like target. Use timescale 1ns/1ps, a 10ns clock, "
        '`include "i2c_lite_bfm.svh", $dumpfile("trace.vcd") and $dumpvars. '
        "Send I2C START + address 7'h42 + W, expect ACK on sda_oe, then STOP. "
        "Log with the [OPENSIM] prefix and finish with "
        "[OPENSIM] PASS test_generated_smoke or [OPENSIM] FAIL test_generated_smoke. "
        "Do not invent ports. Keep the testbench under 120 lines. Return only SystemVerilog.\n\n"
        f"DUT (cited source; this is not a raw waveform):\n{cited}\n"
    )
    _write(artifacts / "01_autotb_prompt.txt", prompt)
    tb_text = render_template(dut_info)
    if use_llm:
        try:
            chat_result = chat(
                [
                    {
                        "role": "system",
                        "content": "You write compact Verilator-friendly SystemVerilog testbenches from cited RTL.",
                    },
                    {"role": "user", "content": prompt},
                ]
            )
            report.llm_invoked = True
            autotb_model = chat_result.model
            report.model = chat_result.model or report.model
            _write(artifacts / "01_autotb_response.txt", chat_result.content)
            _write(
                artifacts / "01_autotb_meta.json",
                json.dumps(
                    {
                        "requested_model": chat_result.requested_model,
                        "model": chat_result.model,
                        "usage": chat_result.usage,
                    },
                    indent=2,
                )
                + "\n",
            )
            import re as _re

            fence = _re.search(
                r"```(?:systemverilog|verilog|sv)?\s*([\s\S]*?)```",
                chat_result.content,
            )
            candidate = fence.group(1) if fence else chat_result.content
            if "module" in candidate and "$display" in candidate:
                tb_text = candidate
                autotb_method = "llm"
            else:
                autotb_method = "llm-unusable-fallback-template"
                autotb_error = "model output was not a usable SystemVerilog testbench"
        except (LLMError, TimeoutError, OSError) as exc:
            report.llm_invoked = True
            autotb_method = "llm-error-fallback-template"
            autotb_error = redact(str(exc))
            _write(artifacts / "01_autotb_error.txt", autotb_error)
    else:
        _write(artifacts / "01_autotb_response.txt", "(deterministic template; LLM not invoked)\n")

    _write(tb_path, tb_text)
    try:
        smoke = run_test(
            "test_generated_smoke",
            dut=golden,
            work_dir=work / "autotb",
            root=root,
            trace=False,
            tb=tb_path,
            top="tb_generated_smoke",
        )
        _write(artifacts / "01_autotb_sim.log", smoke.log_text)
        if smoke.passed:
            status = "pass"
            detail = f"compiled and ran via {autotb_method}"
        else:
            status = "fail"
            detail = f"compiled but smoke test failed via {autotb_method}"
        if autotb_error:
            detail = f"{detail}; {autotb_error}"
    except OpensimError as exc:
        smoke = None
        status = "fail" if autotb_method.startswith("llm") else "error"
        # If the LLM TB did not compile, fall back to the template and try once more.
        detail = redact(str(exc))
        _write(artifacts / "01_autotb_compile_error.txt", detail)
        if autotb_method == "llm":
            autotb_method = "llm-compile-fail-fallback-template"
            _write(tb_path, render_template(dut_info))
            try:
                smoke = run_test(
                    "test_generated_smoke",
                    dut=golden,
                    work_dir=work / "autotb_fallback",
                    root=root,
                    trace=False,
                    tb=tb_path,
                    top="tb_generated_smoke",
                )
                _write(artifacts / "01_autotb_fallback_sim.log", smoke.log_text)
                status = "pass" if smoke.passed else "fail"
                detail = (
                    f"LLM testbench did not compile; template fallback "
                    f"{'passed' if smoke.passed else 'failed'}. First error: {detail[:300]}"
                )
            except OpensimError as exc2:
                status = "error"
                detail = redact(f"LLM TB failed to compile; template fallback also failed: {exc2}")
    report.stages.append(
        StageResult(
            name="autotb",
            status=status,
            detail=detail,
            artifacts={"tb": str(tb_path)},
            model=autotb_model,
            method=autotb_method,
        )
    )

    # --- Stage 2: seed a compare bug in a working copy (golden file stays clean) ---
    work_dut = work / "dut" / "i2c_lite_target.sv"
    if seed:
        seed_compare_bug(golden, work_dut)
        report.stages.append(
            StageResult(
                name="seed",
                status="pass",
                detail="inverted address compare in the working copy only (golden DUT unchanged)",
                artifacts={"dut": str(work_dut)},
            )
        )
    else:
        shutil.copy2(golden, work_dut)
        report.stages.append(
            StageResult(
                name="seed",
                status="skipped",
                detail="no bug seeded; regression may already pass",
                artifacts={"dut": str(work_dut)},
            )
        )

    # --- Stage 3: regression on the working copy ---
    before = run_regress(
        tests=tests,
        dut=work_dut,
        work_dir=work / "regress_before",
        root=root,
        trace=True,
        ingest_fails=False,
    )
    _write(artifacts / "02_regress_before.txt", before.summary_text())
    for r in before.results:
        safe = r.test.replace("/", "_")
        _write(artifacts / "logs_before" / f"{safe}.log", r.log_text)
        if r.wave_text_path and Path(r.wave_text_path).is_file():
            _write(
                artifacts / "wave_before" / f"{safe}.txt",
                Path(r.wave_text_path).read_text(encoding="utf-8"),
            )
        if r.vcd_path:
            try:
                reject_waveform(r.vcd_path)
            except ValueError:
                pass
    before_status = "fail" if before.failed else "pass"
    report.stages.append(
        StageResult(
            name="regress_before",
            status=before_status,
            detail=f"{before.passed} passed / {before.failed} failed / {len(before.results)} total",
        )
    )

    # --- Stage 4: pack cited failure context (or skip if nothing failed) ---
    packed_text = ""
    packed_meta: dict = {}
    if before.failed:
        packed, packed_text = pack_failure_context(
            results=before.results,
            dut=work_dut,
            root=root,
            input_budget=input_budget,
            retrieved_budget=retrieved_budget,
        )
        packed_meta = {
            "query": packed.query,
            "input_budget": packed.input_budget,
            "retrieved_budget": packed.retrieved_budget,
            "packed_tokens": packed.packed_tokens,
            "unused_retrieved_tokens": packed.unused_retrieved_tokens,
            "citations": [it.citation for it in packed.items],
            "item_count": len(packed.items),
        }
        _write(artifacts / "03_pack.txt", packed_text)
        _write(artifacts / "03_pack_meta.json", json.dumps(packed_meta, indent=2) + "\n")
        cites_ok = bool(packed.items) and all(":" in (it.citation or "") for it in packed.items)
        report.stages.append(
            StageResult(
                name="pack",
                status="pass" if cites_ok else "fail",
                detail=(
                    f"packed {packed.packed_tokens}/{packed.retrieved_budget} retrieved tokens, "
                    f"{len(packed.items)} cited items; raw VCD excluded"
                ),
                artifacts={"pack": str(artifacts / "03_pack.txt")},
            )
        )
    else:
        report.stages.append(
            StageResult(
                name="pack",
                status="skipped",
                detail="no failing tests to pack",
            )
        )

    # --- Stage 5: ask the model for a minimal patch (work copy only) ---
    patch_result = PatchApplyResult(False, "none", "not attempted", [])
    patch_method = "skipped"
    if not before.failed:
        report.stages.append(
            StageResult(
                name="model_patch",
                status="skipped",
                detail="no failure, so no patch was requested",
                method="skipped",
            )
        )
    elif use_llm:
        patch_prompt = (
            "A small I2C-like target failed simulation. Using ONLY the packed, "
            "cited context below (text sim log, wave TEXT extract, DUT source "
            "slices with path:line citations), propose a MINIMAL RTL patch that "
            "fixes the failure. Do not dump or request raw waveforms (VCD/FST/FSDB). "
            "Do not invent files outside this working copy of the DUT. "
            "Return a unified diff, a --- SEARCH / --- REPLACE block, or "
            "fenced ```search / ```replace blocks, against "
            "i2c_lite_target.sv.\n\n"
            f"{packed_text}\n"
        )
        _write(artifacts / "04_patch_prompt.txt", patch_prompt)
        try:
            chat_result = chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are a verification assistant. Propose a minimal Verilog "
                            "fix from packed cited logs, wave text, and RTL. Never ask for "
                            "a raw waveform."
                        ),
                    },
                    {"role": "user", "content": patch_prompt},
                ]
            )
            report.llm_invoked = True
            report.model = chat_result.model or report.model
            _write(artifacts / "04_patch_response.txt", chat_result.content)
            _write(
                artifacts / "04_patch_meta.json",
                json.dumps(
                    {
                        "requested_model": chat_result.requested_model,
                        "model": chat_result.model,
                        "usage": chat_result.usage,
                    },
                    indent=2,
                )
                + "\n",
            )
            patch_result = apply_model_patch(
                chat_result.content,
                work_dir=work_dut.parent,
                target=work_dut,
            )
            _write(artifacts / "04_work_dut_after_model.sv", work_dut.read_text(encoding="utf-8"))
            if patch_result.applied:
                patch_method = patch_result.method
                report.stages.append(
                    StageResult(
                        name="model_patch",
                        status="pass",
                        detail=f"applied {patch_result.method}: {patch_result.reason}",
                        model=chat_result.model,
                        method=patch_result.method,
                    )
                )
            else:
                patch_method = "unusable"
                detail = f"model output was unusable ({patch_result.reason})"
                if fallback_scripted and scripted_compare_repair(work_dut):
                    patch_method = "llm-unusable-fallback-scripted"
                    detail += "; applied explicit scripted fallback (not a model success)"
                    report.stages.append(
                        StageResult(
                            name="model_patch",
                            status="unusable",
                            detail=detail,
                            model=chat_result.model,
                            method=patch_method,
                        )
                    )
                else:
                    report.stages.append(
                        StageResult(
                            name="model_patch",
                            status="unusable",
                            detail=detail,
                            model=chat_result.model,
                            method="none",
                        )
                    )
        except (LLMError, TimeoutError, OSError) as exc:
            report.llm_invoked = True
            err = redact(str(exc))
            _write(artifacts / "04_patch_error.txt", err)
            detail = f"model call failed: {err}"
            if fallback_scripted and scripted_compare_repair(work_dut):
                patch_method = "llm-error-fallback-scripted"
                detail += "; applied explicit scripted fallback (not a model success)"
                report.stages.append(
                    StageResult(
                        name="model_patch",
                        status="error",
                        detail=detail,
                        method=patch_method,
                    )
                )
            else:
                report.stages.append(
                    StageResult(
                        name="model_patch",
                        status="error",
                        detail=detail,
                        method="none",
                    )
                )
    else:
        if fallback_scripted and scripted_compare_repair(work_dut):
            patch_method = "scripted-fallback"
            report.stages.append(
                StageResult(
                    name="model_patch",
                    status="skipped",
                    detail="LLM not invoked; explicit scripted fallback applied (deterministic path)",
                    method=patch_method,
                )
            )
        else:
            report.stages.append(
                StageResult(
                    name="model_patch",
                    status="skipped",
                    detail="LLM not invoked; no patch applied",
                    method="skipped",
                )
            )

    # --- Stage 6: re-run regression ---
    after = run_regress(
        tests=tests,
        dut=work_dut,
        work_dir=work / "regress_after",
        root=root,
        trace=False,
        ingest_fails=False,
    )
    _write(artifacts / "05_regress_after.txt", after.summary_text())
    for r in after.results:
        _write(artifacts / "logs_after" / f"{r.test.replace('/', '_')}.log", r.log_text)
    after_status = "pass" if after.failed == 0 else "fail"
    report.stages.append(
        StageResult(
            name="regress_after",
            status=after_status,
            detail=f"{after.passed} passed / {after.failed} failed / {len(after.results)} total",
        )
    )

    if before.failed and after.failed == 0:
        report.fail_then_pass = True
    elif before.failed and after.failed:
        report.fail_then_pass = False
    else:
        report.fail_then_pass = None

    outcome = (
        "fail-then-pass"
        if report.fail_then_pass is True
        else "fail-then-still-fail"
        if report.fail_then_pass is False
        else "no-prior-failure"
    )
    summary = {
        "generated_at": _now_stamp(),
        "model": report.model,
        "requested_model": resolve_model() if use_llm else None,
        "llm_invoked": report.llm_invoked,
        "llm_key_configured": key_present,
        "fail_then_pass": report.fail_then_pass,
        "outcome": outcome,
        "input_budget": input_budget,
        "retrieved_budget": retrieved_budget,
        "stages": [asdict(s) for s in report.stages],
        "artifacts_dir": str(artifacts),
        "notes": (
            "Cloud model is a stand-in for local qwen3.8-27b; Verilator is a stand-in "
            "for VCS/Verdi. This is not offline local-qwen acceptance and not VCS/Verdi "
            "compatibility. Raw waveforms were not sent to the model or memory."
        ),
    }
    report.summary_path = _write(
        artifacts / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    _write(artifacts / "SUMMARY.txt", report.summary_text() + f"outcome: {outcome}\n")
    return report
