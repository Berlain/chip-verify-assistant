"""Apply a model-proposed patch only inside a working copy.

Accepts messy model output: unified diffs (including fenced ```diff),
---/===/** SEARCH-REPLACE with a flexible dash count, BEGIN/END PATCH,
fenced ```search / ```replace (any case, extra language tags, aliases),
and patches buried in prose or extra fences. Prefers a unique
search/replace or a work-copy-safe diff over failing closed. Never
applies outside the work copy. If truly unusable, fails honestly.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ingest.memory import is_waveform_path

from .llm import redact

SEARCH_FENCE_TAGS = {
    "search",
    "old",
    "before",
    "original",
    "src",
    "from",
    "minus",
}
REPLACE_FENCE_TAGS = {
    "replace",
    "replacement",
    "new",
    "after",
    "dest",
    "dst",
    "to",
    "patched",
    "plus",
}


@dataclass
class PatchApplyResult:
    applied: bool
    method: str  # unified-diff | search-replace | full-file | none
    reason: str
    changed_files: list[str]


# Generic fenced block with a language tag (first token) and optional extras.
_FENCE_TAGGED_RE = re.compile(r"```([^\n`]*)\n([\s\S]*?)```")
# Older extractor used by _extract_candidates for diffs / full files.
_FENCE_RE = re.compile(
    r"```(?:diff|patch|systemverilog|verilog|sv|text|system.?verilog)?\s*([\s\S]*?)```",
    re.I,
)

# <<<<<<< SEARCH / SEARCH: plus dash/star/equals headers of length >= 2.
_SEARCH_HEADER_RE = re.compile(
    r"(?im)^(?:<<<<<<<[ \t]*SEARCH|(?:SEARCH[ \t]*:)|[ \t]*[-*=]{2,}[ \t]*SEARCH[ \t]*[-*=]*[ \t]*)$"
)
_REPLACE_HEADER_RE = re.compile(
    r"(?im)^(?:=======+[ \t]*REPLACE(?:[ \t]*=======+)?|=======+|>>>>>>>+[ \t]*REPLACE|(?:REPLACE[ \t]*:)|[ \t]*[-*=]{2,}[ \t]*REPLACE[ \t]*[-*=]*[ \t]*)$"
)
_END_HEADER_RE = re.compile(
    r"(?im)^(?:>>>>>>>[ \t]*REPLACE|[ \t]*[-*=]{2,}[ \t]*END(?:[ \t]+(?:SEARCH|REPLACE|PATCH))?[ \t]*[-*=]*[ \t]*|END[ \t]+(?:SEARCH|REPLACE|PATCH)[ \t]*)$"
)

_BEGIN_PATCH_RE = re.compile(
    r"(?is)(?:\*{0,3}\s*)?BEGIN[ \t]+PATCH\s*(.*?)\s*(?:\*{0,3}\s*)?END[ \t]+PATCH"
)
_APPLY_PATCH_RE = re.compile(
    r"(?is)\*{0,3}\s*Begin[ \t]+Patch\s*([\s\S]*?)\*{0,3}\s*End[ \t]+Patch"
)

# Prose labels immediately before a fence: Search: ```sv ...
_LABEL_FENCE_RE = re.compile(
    r"(?is)(?:^|\n)[ \t]*(search|old|before|original|replace|new|after)[ \t]*:[ \t]*\n```[^\n`]*\n([\s\S]*?)```"
)


def _normalize_tag(raw: str) -> str:
    token = (raw or "").strip().split()[0] if (raw or "").strip() else ""
    token = token.strip("`").lower()
    token = re.sub(r"[^a-z]+", "", token)
    # searchblock / searchsv / replaceblock → prefix match
    for tag in SEARCH_FENCE_TAGS:
        if token == tag or token.startswith(tag):
            return "search"
    for tag in REPLACE_FENCE_TAGS:
        if token == tag or token.startswith(tag):
            return "replace"
    if token in {"diff", "patch", "udiff"}:
        return "diff"
    return token


def _extract_candidates(reply: str) -> list[str]:
    text = reply or ""
    fences = [m.group(1).strip() for m in _FENCE_RE.finditer(text)]
    # Also keep tagged fence bodies (search/replace/diff/sv) as candidates.
    for m in _FENCE_TAGGED_RE.finditer(text):
        body = (m.group(2) or "").strip()
        if body and body not in fences:
            fences.append(body)
    if fences:
        return fences + [text]
    return [text]


def _looks_like_diff(text: str) -> bool:
    # Require a hunk or a +++ file header. A lone "--- SEARCH" line is not a diff.
    if re.search(r"(?im)^[ \t]*[-*=]{2,}[ \t]*SEARCH\b", text or ""):
        if not re.search(r"(?m)^(\+\+\+ |@@ )", text or ""):
            return False
    return bool(re.search(r"(?m)^(\+\+\+ |@@ )", text or ""))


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
        if p != "/dev/null" and not p.startswith("SEARCH") and not p.startswith("REPLACE"):
            paths.append(p)
    return paths


def _apply_unified_diff(diff_text: str, work_dir: Path, default_file: Path) -> PatchApplyResult:
    work_dir = work_dir.resolve()
    for p in _parse_diff_paths(diff_text):
        candidate = (work_dir / Path(p).name).resolve()
        alt = (work_dir / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
        if not (_safe_under(candidate, work_dir) or _safe_under(alt, work_dir)):
            return PatchApplyResult(False, "none", f"diff path escapes work copy: {p}", [])
        if is_waveform_path(p) or is_waveform_path(candidate):
            return PatchApplyResult(False, "none", f"refusing to patch a waveform path: {p}", [])

    rewritten = []
    for line in diff_text.splitlines():
        if line.startswith("--- ") or line.startswith("+++ "):
            prefix = line[:4]
            rest = line[4:].strip()
            if rest != "/dev/null" and not rest.upper().startswith("SEARCH") and not rest.upper().startswith("REPLACE"):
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


def _pairs_from_header_blocks(text: str) -> list[tuple[str, str]]:
    """Parse SEARCH / REPLACE blocks with flexible header punctuation."""
    pairs: list[tuple[str, str]] = []
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        if not _SEARCH_HEADER_RE.match(lines[i]):
            i += 1
            continue
        i += 1
        old_lines: list[str] = []
        while i < len(lines) and not _REPLACE_HEADER_RE.match(lines[i]) and not _SEARCH_HEADER_RE.match(lines[i]):
            if lines[i].strip() == "```":
                break
            old_lines.append(lines[i])
            i += 1
        if i >= len(lines) or not _REPLACE_HEADER_RE.match(lines[i]):
            continue
        i += 1
        new_lines: list[str] = []
        while i < len(lines) and not _END_HEADER_RE.match(lines[i]) and not _SEARCH_HEADER_RE.match(lines[i]):
            if lines[i].strip() == "```":
                break
            new_lines.append(lines[i])
            i += 1
        if i < len(lines) and _END_HEADER_RE.match(lines[i]):
            i += 1
        old, new = "\n".join(old_lines).rstrip("\n"), "\n".join(new_lines).rstrip("\n")
        if old and new:
            pairs.append((old, new))
    return pairs


def _pairs_from_tagged_fences(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    blocks = [( _normalize_tag(m.group(1)), (m.group(2) or "").rstrip("\n") ) for m in _FENCE_TAGGED_RE.finditer(text or "")]
    # Consecutive search/replace fences, allowing a blank or short prose gap
    # (the fences themselves are already sequential in the match list).
    i = 0
    while i < len(blocks) - 1:
        tag_a, body_a = blocks[i]
        tag_b, body_b = blocks[i + 1]
        if tag_a == "search" and tag_b == "replace" and body_a and body_b:
            pairs.append((body_a, body_b))
            i += 2
            continue
        i += 1
    return pairs


def _pairs_from_labeled_fences(text: str) -> list[tuple[str, str]]:
    labeled: list[tuple[str, str]] = []
    for m in _LABEL_FENCE_RE.finditer(text or ""):
        labeled.append((m.group(1).lower(), (m.group(2) or "").rstrip("\n")))
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(labeled) - 1:
        a, b = labeled[i], labeled[i + 1]
        if a[0] in SEARCH_FENCE_TAGS and b[0] in REPLACE_FENCE_TAGS and a[1] and b[1]:
            pairs.append((a[1], b[1]))
            i += 2
            continue
        i += 1
    return pairs


def _hunks_to_pairs(block: str) -> list[tuple[str, str]]:
    """Turn unified-diff hunks into unique search/replace pairs."""
    pairs: list[tuple[str, str]] = []
    hunks = re.split(r"(?m)^@@.*$", block)
    for hunk in hunks[1:]:
        old_lines: list[str] = []
        new_lines: list[str] = []
        for line in hunk.splitlines():
            if line.startswith("---") or line.startswith("+++"):
                continue
            if line.startswith("\\"):
                continue
            if line.startswith("-"):
                old_lines.append(line[1:])
            elif line.startswith("+"):
                new_lines.append(line[1:])
            else:
                ctx = line[1:] if line.startswith(" ") else line
                old_lines.append(ctx)
                new_lines.append(ctx)
        old, new = "\n".join(old_lines).rstrip("\n"), "\n".join(new_lines).rstrip("\n")
        if old and new and old != new:
            pairs.append((old, new))
    return pairs


def _pairs_from_begin_patch(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for cre in (_BEGIN_PATCH_RE, _APPLY_PATCH_RE):
        for m in cre.finditer(text or ""):
            body = m.group(1) or ""
            pairs.extend(_pairs_from_header_blocks(body))
            pairs.extend(_hunks_to_pairs(body))
    return pairs


def _iter_search_replace_pairs(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(old: str, new: str) -> None:
        old, new = (old or "").rstrip("\n"), (new or "").rstrip("\n")
        if old and new and old != new and (old, new) not in seen:
            seen.add((old, new))
            pairs.append((old, new))

    blob = text or ""
    for old, new in _pairs_from_header_blocks(blob):
        add(old, new)
    for old, new in _pairs_from_tagged_fences(blob):
        add(old, new)
    for old, new in _pairs_from_labeled_fences(blob):
        add(old, new)
    for old, new in _pairs_from_begin_patch(blob):
        add(old, new)
    for old, new in _hunks_to_pairs(blob):
        add(old, new)
    return pairs


def _token_pattern(old: str) -> str | None:
    """Build a whitespace-flexible regex for a substantial snippet."""
    s = old.strip()
    if len(s) < 10:
        return None
    tokens = re.findall(
        r"[A-Za-z_]\w*|\d+|==|!=|<=|>=|&&|\|\||[()[\]{}.,;:<>=!|&~^+#*/-]",
        s,
    )
    if len(tokens) < 3:
        return None
    return r"\s*".join(re.escape(tok) for tok in tokens)


def _flex_span(text: str, old: str) -> tuple[int, int] | None:
    """Exact match, or a unique whitespace-flexible match of a substantial snippet."""
    if old in text:
        idx = text.find(old)
        if text.count(old) == 1:
            return idx, idx + len(old)
        return None
    pattern = _token_pattern(old)
    if not pattern:
        return None
    matches = list(re.finditer(pattern, text))
    if len(matches) == 1:
        return matches[0].start(), matches[0].end()
    return None


def _apply_search_replace_pair(old: str, new: str, target: Path) -> PatchApplyResult:
    text = target.read_text(encoding="utf-8")
    span = _flex_span(text, old)
    if span is None:
        if old not in text:
            return PatchApplyResult(False, "none", "search text not found in the work copy", [])
        return PatchApplyResult(False, "none", "search text is not unique in the work copy", [])
    start, end = span
    # Refuse a destructive wipe of the DUT module.
    proposed = text[:start] + new + text[end:]
    if re.search(r"\bmodule\s+i2c_lite_target\b", text) and not re.search(
        r"\bmodule\s+i2c_lite_target\b", proposed
    ):
        return PatchApplyResult(False, "none", "refusing a destructive patch that removes module i2c_lite_target", [])
    target.write_text(proposed, encoding="utf-8")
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


def _looks_like_patch_wrapper(text: str) -> bool:
    """True when the blob is a patch message, not a raw replacement file."""
    if _SEARCH_HEADER_RE.search(text or "") and _REPLACE_HEADER_RE.search(text or ""):
        return True
    if re.search(r"(?im)^(?:\*{0,3}\s*)?(BEGIN[ \t]+PATCH|Begin[ \t]+Patch)\b", text or ""):
        return True
    return False


def _apply_full_file(blob: str, target: Path) -> PatchApplyResult:
    text = blob.strip()
    if _looks_like_patch_wrapper(text):
        return PatchApplyResult(False, "none", "full-file candidate looks like a patch wrapper", [])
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


def _iter_diff_candidates(reply: str) -> list[str]:
    cands: list[str] = []
    seen: set[str] = set()

    def add(blob: str) -> None:
        blob = (blob or "").strip()
        if blob and blob not in seen and _looks_like_diff(blob):
            seen.add(blob)
            cands.append(blob)

    for m in _FENCE_TAGGED_RE.finditer(reply or ""):
        tag = _normalize_tag(m.group(1))
        body = m.group(2) or ""
        if tag in {"diff", "patch"} or _looks_like_diff(body):
            add(body)
    add(reply)
    for cre in (_BEGIN_PATCH_RE, _APPLY_PATCH_RE):
        for m in cre.finditer(reply or ""):
            add(m.group(1) or "")
    return cands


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
    # Prefer paired search/replace from the full reply so fenced blocks are
    # not split into unrelated fence bodies, and so a later good candidate can
    # still apply after an earlier unusable one.
    for old, new in _iter_search_replace_pairs(reply):
        result = _apply_search_replace_pair(old, new, target)
        if result.applied:
            return result
        if "destructive" in result.reason:
            return result
        last = result
    for cand in _iter_diff_candidates(reply):
        result = _apply_unified_diff(cand, work_dir, target)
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
