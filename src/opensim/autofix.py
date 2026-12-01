"""Seeded-bug fail-then-pass loop. Not general automatic debug of arbitrary RTL."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .paths import dut_path, repo_root
from .run import OpensimError, SimResult, run_test

SEED_PARAM = "SEED_BUG_INVERT_ADDR"
_SEED_RE = re.compile(
    r"(parameter\s+bit\s+SEED_BUG_INVERT_ADDR\s*=\s*1'b)([01])"
)


@dataclass
class AutofixReport:
    seeded_dut: Path
    before: SimResult
    after: SimResult
    repair: str  # scripted | llm | llm-fallback-scripted
    patched: bool
    wave_text_path: Path | None = None

    def summary_text(self) -> str:
        def _st(r: SimResult) -> str:
            return "PASS" if r.passed else "FAIL"

        return (
            "OPENSIM AUTOFIX (seeded bug in a DUT copy; not general RTL debug)\n"
            f"  seeded_dut: {self.seeded_dut}\n"
            f"  repair: {self.repair}  patched={self.patched}\n"
            f"  before: {_st(self.before)}  log={self.before.log_path}\n"
            f"  after:  {_st(self.after)}  log={self.after.log_path}\n"
            f"  fail_then_pass: {((not self.before.passed) and self.after.passed)}\n"
            + (f"  wave_text: {self.wave_text_path}\n" if self.wave_text_path else "")
        )


def seed_bug(src: Path, dest: Path) -> Path:
    text = Path(src).read_text(encoding="utf-8")
    if not _SEED_RE.search(text):
        raise OpensimError(f"{src} has no {SEED_PARAM} hook")
    new, n = _SEED_RE.subn(r"\g<1>1", text, count=1)
    if n != 1:
        raise OpensimError(f"failed to seed {SEED_PARAM} in {src}")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(new, encoding="utf-8")
    return dest


def scripted_repair(path: Path) -> bool:
    text = Path(path).read_text(encoding="utf-8")
    new, n = _SEED_RE.subn(r"\g<1>0", text, count=1)
    if n != 1:
        return False
    if new == text:
        return False
    Path(path).write_text(new, encoding="utf-8")
    return True


def _llm_repair(path: Path, before: SimResult) -> bool:
    """Best-effort LLM repair for the standalone autofix command.

    The closed-loop command is the packed-context path and does not tell the
    model about a seed hook. This helper stays conservative and only applies
    a change via the scripted hook if the model independently produces that
    assignment. Prefer `opensim.cli closed-loop` for the real loop.
    """
    from .llm import LLMError, api_key_configured, chat
    from .patchutil import apply_model_patch

    if not api_key_configured():
        return False
    wave = ""
    if before.wave_text_path and before.wave_text_path.is_file():
        wave = before.wave_text_path.read_text(encoding="utf-8")[:4000]
    dut = Path(path).read_text(encoding="utf-8")
    prompt = (
        "A simulation of this I2C-like target failed. Using only the cited log, "
        "optional wave text (not a raw waveform), and DUT source, propose a "
        "minimal RTL patch. Return a unified diff or a SEARCH/REPLACE block. "
        "Do not invent files outside this DUT.\n\n"
        f"DUT source ({path.name}):\n{dut}\n\nLOG:\n{before.log_text[-3000:]}\n"
    )
    if wave:
        prompt += f"\nWAVE TEXT (not a raw waveform):\n{wave}\n"
    try:
        result = chat(
            [
                {
                    "role": "system",
                    "content": "You propose a minimal Verilog fix from failing logs and cited source.",
                },
                {"role": "user", "content": prompt},
            ]
        )
        reply = result.content
    except LLMError:
        return False
    applied = apply_model_patch(reply, work_dir=Path(path).parent, target=Path(path))
    if applied.applied:
        return True
    # Last-resort: only if the model itself proposed this assignment.
    if re.search(r"SEED_BUG_INVERT_ADDR\s*=\s*1'b0", reply or ""):
        return scripted_repair(path)
    return False


def run_autofix(
    *,
    test: str = "test_addr_ack",
    repair: str = "scripted",  # scripted | llm
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = True,
) -> AutofixReport:
    root = root or repo_root()
    work = Path(work_dir) if work_dir else (root / "sim" / "work" / "autofix")
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    seeded = seed_bug(dut_path(root), work / "i2c_lite_target.sv")

    before = run_test(
        test,
        dut=seeded,
        work_dir=work / "before",
        root=root,
        trace=trace,
        extract_wave=trace,
    )
    method = repair
    patched = False
    if repair == "llm":
        patched = _llm_repair(seeded, before)
        method = "llm" if patched else "llm-fallback-scripted"
        if not patched:
            patched = scripted_repair(seeded)
    else:
        method = "scripted"
        patched = scripted_repair(seeded)
    if not patched:
        raise OpensimError("autofix could not apply a repair to the seeded DUT copy")

    after = run_test(
        test,
        dut=seeded,
        work_dir=work / "after",
        root=root,
        trace=False,
        extract_wave=False,
    )
    return AutofixReport(
        seeded_dut=seeded,
        before=before,
        after=after,
        repair=method,
        patched=patched,
        wave_text_path=before.wave_text_path,
    )
