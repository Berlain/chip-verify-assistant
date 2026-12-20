"""L0 artifact verdict replay: re-judge archived RTL, never regenerate.

Design: docs/eval-pyramid-implementation.md section 2. Input is an
archived artifact tree (eval runner layout
``<root>/<group>/<spec_id>/run<N>/ws/gen/<spec_id>/rtl/<module>.sv``
or an explicit manifest); each final RTL is judged through the same
formal path as the eval gate -- gold TB + simrun wrapper (nonce
marker + scoreboard). Output JSON mirrors the verdict-rerun record
format. Replay is diagnostic only: it never changes a formal score
and is not a success rate.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .evalset import EvalSet, load_evalset

NONCE = "eval-replay"


def wrapper_verdict(rtl: Path, tb: Path, timeout_s: int = 60) -> dict[str, Any]:
    """One formal-path verdict; failures return, never raise."""
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        return {"verdict": "error", "checks": None, "errors": None,
                "detail": "iverilog/vvp not on PATH"}
    try:
        from simrun.runner import _wrapper_sv
    except ImportError:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from simrun.runner import _wrapper_sv
    m = re.search(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)",
                  tb.read_text(encoding="utf-8"))
    if not m:
        return {"verdict": "error", "checks": None, "errors": None,
                "detail": f"no module in {tb.name}"}
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / "simrun_wrapper.sv").write_text(
            _wrapper_sv(m.group(1), tb.stem, NONCE), encoding="utf-8")
        out = td_path / "sim.vvp"
        try:
            comp = subprocess.run(
                ["iverilog", "-g2012", "-s", "simrun_wrapper", "-o", str(out),
                 str(rtl), str(tb), str(td_path / "simrun_wrapper.sv")],
                capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {"verdict": "timeout", "checks": None, "errors": None,
                    "detail": "compile timeout"}
        if comp.returncode != 0:
            return {"verdict": "compile_error", "checks": None,
                    "errors": None, "detail": comp.stderr.strip()[-400:]}
        try:
            run = subprocess.run(["vvp", str(out)], cwd=td,
                                 capture_output=True, text=True,
                                 timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {"verdict": "timeout", "checks": None, "errors": None,
                    "detail": "sim timeout"}
        scoreboard = td_path / "scoreboard.json"
        checks = errors = None
        if scoreboard.is_file():
            data = json.loads(scoreboard.read_text(encoding="utf-8"))
            checks, errors = int(data["checks"]), int(data["errors"])
        passed = f"[SIMRUN] PASS nonce={NONCE}" in run.stdout \
            and errors == 0
        return {"verdict": "pass" if passed else "fail",
                "checks": checks, "errors": errors,
                "detail": "" if passed else run.stdout.strip()[-400:]}


def discover_artifacts(root: Path) -> list[dict[str, Any]]:
    """Find final RTL artifacts in an eval runner work tree."""
    rows = []
    for rtl in sorted(Path(root).rglob("ws/gen/*/rtl/*.sv")):
        parts = rtl.parts
        try:
            run_idx = next(i for i, p in enumerate(parts)
                           if re.fullmatch(r"run\d+", p))
        except StopIteration:
            continue
        spec_id = parts[run_idx - 1]
        group = parts[run_idx - 2] if run_idx >= 2 else ""
        rows.append({"group": group, "spec_id": spec_id,
                     "run": int(parts[run_idx][3:]), "rtl": str(rtl)})
    return rows


def replay(root: Path, artifact_root: Path,
           group: str | None = None) -> dict[str, Any]:
    """Replay verdicts for archived artifacts against the frozen set."""
    es: EvalSet = load_evalset(root)
    by_id = {q.id: q for q in es.questions}
    rows = []
    for art in discover_artifacts(artifact_root):
        if group and art["group"] != group:
            continue
        q = by_id.get(art["spec_id"])
        if q is None:
            rows.append({**art, "layer": None, "verdict": "unknown_spec",
                         "checks": None, "errors": None,
                         "detail": "spec not in frozen set"})
            continue
        verdict = wrapper_verdict(Path(art["rtl"]), es.root / q.gold_tb)
        rows.append({"group": art["group"], "spec_id": art["spec_id"],
                     "layer": q.layer, "run": art["run"], **verdict})
    summary: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = summary.setdefault(row["group"], {"pass": 0, "total": 0})
        bucket["total"] += 1
        if row["verdict"] == "pass":
            bucket["pass"] += 1
    return {
        "note": "diagnostic verdict-stage replay on final artifacts; "
                "formal scores unchanged; not a success rate",
        "freeze_digest": es.freeze_digest(),
        "summary": summary,
        "rows": rows,
    }
