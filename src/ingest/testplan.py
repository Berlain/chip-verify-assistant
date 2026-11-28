"""Chunk OpenTitan-style HJSON testplans by named testpoint / covergroup.

Plain markdown splitting cuts through testpoint boundaries and leaves generic
titles like "i2c_testplan (7)", which buries host_mode_clock_stretching and
host_mode_halt_on_nak in the ranker. C2 can reuse this for company testplans
that follow the same name/desc/tests shape.
"""

from __future__ import annotations

import re
from pathlib import Path

from .chunk import Chunk, estimate_tokens

_NAME_RE = re.compile(r'^\s*name:\s*"?([A-Za-z_][\w]*)"?\s*$')
_TESTS_RE = re.compile(r"tests:\s*\[(.*?)\]", re.DOTALL)
_TEST_ITEM_RE = re.compile(r'"([^"]+)"')
_SECTION_RE = re.compile(r"^\s*(testpoints|covergroups)\s*:\s*\[")
_TRIPLE = "'''"


def _extract_tests(block: str) -> list[str]:
    found: list[str] = []
    for match in _TESTS_RE.finditer(block):
        for name in _TEST_ITEM_RE.findall(match.group(1)):
            if name and name not in found:
                found.append(name)
    return found


def _entry_blocks(lines: list[str]) -> list[tuple[str, str, int, int, str]]:
    """Return (section, name, start_line, end_line, body) for each named entry."""
    entries: list[tuple[str, str, int, int, str]] = []
    section = ""
    i = 0
    n = len(lines)
    while i < n:
        sec = _SECTION_RE.match(lines[i])
        if sec:
            section = sec.group(1)
            i += 1
            continue
        # An entry starts with a '{' line followed by name: ...
        if section and lines[i].strip() == "{" and i + 1 < n:
            name_m = _NAME_RE.match(lines[i + 1])
            if name_m:
                open_indent = len(lines[i]) - len(lines[i].lstrip())
                in_triple = False
                start = i  # include the opening brace
                j = i + 1
                end = n - 1
                while j < n:
                    line = lines[j]
                    # Count triple-quote toggles; ignore braces inside desc strings.
                    if _TRIPLE in line:
                        in_triple = in_triple ^ (line.count(_TRIPLE) % 2 == 1)
                    if (
                        not in_triple
                        and line.strip() == "}"
                        and (len(line) - len(line.lstrip())) == open_indent
                    ):
                        end = j
                        break
                    j += 1
                body = "\n".join(lines[start : end + 1]).strip()
                entries.append((section, name_m.group(1), start + 1, end + 1, body))
                i = end + 1
                continue
        i += 1
    return entries


def chunk_testplan(path: Path, rel_path: str, source_type: str = "spec") -> list[Chunk]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    if not lines:
        return []
    plan_name = Path(rel_path).stem
    entries = _entry_blocks(lines)
    chunks: list[Chunk] = []
    idx = 0

    first_start = entries[0][2] if entries else len(lines) + 1
    if first_start > 1:
        pre = "\n".join(lines[: first_start - 1]).strip()
        if pre:
            chunks.append(
                Chunk(
                    chunk_id=f"{rel_path}:{idx}",
                    source_type=source_type,
                    path=rel_path,
                    title=plan_name,
                    start_line=1,
                    end_line=first_start - 1,
                    text=pre,
                    tokens=estimate_tokens(pre),
                )
            )
            idx += 1

    for section, name, start, end, body in entries:
        if not body:
            continue
        tests = _extract_tests(body)
        title = f"{plan_name} > {section} > {name}" if section else f"{plan_name} > {name}"
        if tests:
            title = f"{title} ({', '.join(tests[:4])})"
        symbols = [name, *tests]
        chunks.append(
            Chunk(
                chunk_id=f"{rel_path}:{idx}",
                source_type=source_type,
                path=rel_path,
                title=title,
                start_line=start,
                end_line=end,
                text=body,
                tokens=estimate_tokens(body),
                symbols=symbols,
                extras={"testpoint": name, "section": section, "tests": tests},
            )
        )
        idx += 1
    return chunks
