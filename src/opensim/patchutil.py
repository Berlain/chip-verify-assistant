"""Apply a model-proposed patch only inside a working copy."""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ingest.memory import is_waveform_path

from .llm import redact


@dataclass
class PatchApplyResult:
    applied: bool
    method: str  # unified-diff | search-replace | full-file | none
    reason: str
    changed_files: list[str]


_FENCE_RE = re.compile(r"```(?:diff|patch|systemverilog|verilog|sv|text)?\s*([\s\S]*?)```", re.I)
_SEARCH_RE = re.compile(
    r"(?:<<<<<<< SEARCH|--- SEARCH(?:\s+---)?|SEARCH:)\s*\n([\s\S]+?)\n(?:=======|======= REPLACE|--- REPLACE(?:\s+---)?|REPLACE:)\s*\n([\s\S]+?)(?:\n>>>>>>> REPLACE|\n--- END ---|\Z)",
    re.I,
)


def _extract_candidates(reply: str) -> list[str]:
    text = reply or ""
    fences = [m.group(1).strip() for m in _FENCE_RE.finditer(text)]
    if fences:
        return fences + [text]
    return [text]


def _looks_like_diff(text: str) -> bool:
    # Require a hunk or a +++ file header. A lone "--- SEARCH" line is not a diff.
    return bool(re.search(r"(?m)^(\+\+\+ |@@ )", text))


def _safe_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _parse_diff_paths(diff_text: str) -> list[str]:
    paths: list[str] = []
    for m in re.finditer(r"(?m)^(?:---|\+\+\+)\s+(?:[ab]/)?([^\s\t]+)", diff_text):
        p = m.group(1).strip()
        if p != "/dev/null":
            paths.append(p)
    return paths


def _apply_unified_diff(diff_text: str, work_dir: Path, default_file: Path) -> PatchApplyResult:
    work_dir = work_dir.resolve()
    for p in _parse_diff_paths(diff_text):
        candidate = (work_dir / Path(p).name).resolve()
        # Also allow paths relative to work_dir.
        alt = (work_dir / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
        if not (_safe_under(candidate, work_dir) or _safe_under(alt, work_dir)):
            return PatchApplyResult(False, "none", f"diff path escapes work copy: {p}", [])
        if is_waveform_path(p) or is_waveform_path(candidate):
            return PatchApplyResult(False, "none", f"refusing to patch a waveform path: {p}", [])

    # Rewrite file headers to the default DUT filename inside work_dir so
    # models can say "a/i2c_lite_target.sv" without a full path.
    rewritten = []
    for line in diff_text.splitlines():
        if line.startswith("--- ") or line.startswith("+++ "):
            prefix = line[:4]
            rest = line[4:].strip()
            if rest != "/dev/null":
                name = Path(rest.replace("a/", "").replace("b/", "")).name
                rewritten.append(f"{prefix}{name}")
                continue
        rewritten.append(line)
    body = "\n".join(rewritten) + "\n"
    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False, encoding="utf-8") as tmp:
        tmp.write(body)
        tmp_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            ["patch", "-p0", "--forward", "--no-backup-if-mismatch", "-i", str(tmp_path)],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
        )
    finally:
        tmp_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        return PatchApplyResult(
            False,
            "none",
            redact(f"patch rejected: {(proc.stderr or proc.stdout or '')[:400]}"),
            [],
        )
    return PatchApplyResult(True, "unified-diff", "applied unified diff in the work copy", [str(default_file)])


# Fenced ```search / ```replace (used by qwen3.8-27b on the clean live run).
_FENCED_SEARCH_REPLACE_RE = re.compile(
    r"```search\s*\n([\s\S]*?)```\s*```replace\s*\n([\s\S]*?)```",
    re.I,
)


def _iter_search_replace_pairs(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(old: str, new: str) -> None:
        old, new = old.rstrip("\n"), new.rstrip("\n")
        if old and new and (old, new) not in seen:
            seen.add((old, new))
            pairs.append((old, new))

    for m in _SEARCH_RE.finditer(text or ""):
        add(m.group(1), m.group(2))
    for m in _FENCED_SEARCH_REPLACE_RE.finditer(text or ""):
        add(m.group(1), m.group(2))
    return pairs


def _apply_search_replace_pair(old: str, new: str, target: Path) -> PatchApplyResult:
    text = target.read_text(encoding="utf-8")
    if old not in text:
        return PatchApplyResult(False, "none", "search text not found in the work copy", [])
    if text.count(old) != 1:
        return PatchApplyResult(False, "none", "search text is not unique in the work copy", [])
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
    return PatchApplyResult(True, "search-replace", "applied unique search/replace in the work copy", [str(target)])


def _apply_search_replace(blob: str, target: Path) -> PatchApplyResult:
    pairs = _iter_search_replace_pairs(blob)
    if not pairs:
        return PatchApplyResult(False, "none", "no search/replace block", [])
    last = PatchApplyResult(False, "none", "no search/replace block", [])
    for old, new in pairs:
        last = _apply_search_replace_pair(old, new, target)
        if last.applied:
            return last
    return last


def _apply_full_file(blob: str, target: Path) -> PatchApplyResult:
    text = blob.strip()
    # Drop a leading language comment line if present.
    if not re.search(r"\bmodule\s+i2c_lite_target\b", text):
        return PatchApplyResult(False, "none", "full-file candidate lacks module i2c_lite_target", [])
    if "endmodule" not in text:
        return PatchApplyResult(False, "none", "full-file candidate has no endmodule", [])
    original = target.read_text(encoding="utf-8")
    orig_lines = max(len(original.splitlines()), 1)
    new_lines = len(text.splitlines())
    if new_lines > orig_lines * 3 or new_lines < orig_lines // 3:
        return PatchApplyResult(
            False,
            "none",
            f"full-file candidate size looks unsafe ({new_lines} vs {orig_lines} lines)",
            [],
        )
    target.write_text(text + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
    return PatchApplyResult(True, "full-file", "replaced work-copy DUT with a full-file proposal", [str(target)])


def apply_model_patch(reply: str, *, work_dir: Path, target: Path) -> PatchApplyResult:
    """Try to apply a model reply as a patch, only to files under work_dir."""
    work_dir = Path(work_dir)
    target = Path(target)
    if not _safe_under(target, work_dir):
        return PatchApplyResult(False, "none", "target is not inside the work copy", [])
    if is_waveform_path(target):
        return PatchApplyResult(False, "none", "refusing to patch a waveform path", [])
    if not (reply or "").strip():
        return PatchApplyResult(False, "none", "model reply was empty", [])

    last = PatchApplyResult(False, "none", "unrecognized patch format", [])
    # Prefer paired search/replace from the full reply so fenced ```search / ```replace
    # blocks are not split into unrelated fence bodies.
    for old, new in _iter_search_replace_pairs(reply):
        result = _apply_search_replace_pair(old, new, target)
        if result.applied:
            return result
        last = result
    for cand in _extract_candidates(reply):
        if _looks_like_diff(cand):
            result = _apply_unified_diff(cand, work_dir, target)
            if result.applied:
                return result
            last = result
        result = _apply_search_replace(cand, target)
        if result.applied:
            return result
        last = result
        result = _apply_full_file(cand, target)
        if result.applied:
            return result
        last = result
    return last
