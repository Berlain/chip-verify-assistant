from __future__ import annotations

import re
from html import unescape
from pathlib import Path

from .chunk import Chunk, estimate_tokens

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_MAX_CHARS = 3500
_OVERLAP_CHARS = 400


def _clean_heading(text: str) -> str:
    text = re.sub(r"`+|\[|\]|\(.*?\)$", "", text).strip()
    return re.sub(r"\s+", " ", text)


def _body_after_heading(body: str) -> str:
    """Return section text with the leading markdown heading line removed."""
    lines = (body or "").splitlines()
    if lines and _HEADING_RE.match(lines[0]):
        return "\n".join(lines[1:]).strip()
    return (body or "").strip()


def _split_oversized(text: str, start_line: int, base_title: str) -> list[tuple[str, int, int, str]]:
    """Return (title, start, end, body) pieces, splitting long sections."""
    lines = text.splitlines()
    if len(text) <= _MAX_CHARS:
        end = start_line + max(len(lines) - 1, 0)
        return [(base_title, start_line, end, text.strip())]

    pieces: list[tuple[str, int, int, str]] = []
    buf: list[str] = []
    buf_start = start_line
    part = 1
    char_count = 0
    line_no = start_line
    for line in lines:
        buf.append(line)
        char_count += len(line) + 1
        if char_count >= _MAX_CHARS:
            body = "\n".join(buf).strip()
            title = f"{base_title} ({part})" if base_title else f"part {part}"
            pieces.append((title, buf_start, line_no, body))
            # overlap
            overlap: list[str] = []
            o = 0
            for prev in reversed(buf):
                overlap.insert(0, prev)
                o += len(prev) + 1
                if o >= _OVERLAP_CHARS:
                    break
            buf = overlap
            buf_start = line_no - len(overlap) + 1
            char_count = sum(len(x) + 1 for x in buf)
            part += 1
        line_no += 1
    if buf:
        body = "\n".join(buf).strip()
        if body:
            title = f"{base_title} ({part})" if part > 1 and base_title else base_title
            pieces.append((title, buf_start, start_line + max(len(lines) - 1, 0), body))
    return pieces


def chunk_markdown(path: Path, rel_path: str, source_type: str = "spec") -> list[Chunk]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    headings: list[tuple[int, int, str]] = []  # line_idx 0-based, level, title
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if m:
            headings.append((i, len(m.group(1)), _clean_heading(m.group(2))))

    chunks: list[Chunk] = []
    if not headings:
        pieces = _split_oversized(raw, 1, path.stem)
        for idx, (title, start, end, body) in enumerate(pieces):
            if not body:
                continue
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
                )
            )
        return chunks

    # preamble before first heading
    sections: list[tuple[str, int, int, str]] = []  # title, start_line 1-based, end, text
    if headings[0][0] > 0:
        pre = "\n".join(lines[: headings[0][0]]).strip()
        if pre:
            sections.extend(_split_oversized(pre, 1, path.stem))

    for i, (start_idx, level, title) in enumerate(headings):
        end_idx = headings[i + 1][0] if i + 1 < len(headings) else len(lines)
        # include heading line in the body
        body = "\n".join(lines[start_idx:end_idx]).strip()
        trail: list[str] = [title]
        # parent headings
        for prev_idx, prev_level, prev_title in reversed(headings[:i]):
            if prev_level < level:
                trail.insert(0, prev_title)
                level = prev_level
        full_title = " > ".join(trail)
        sections.extend(_split_oversized(body, start_idx + 1, full_title))

    for idx, (title, start, end, body) in enumerate(sections):
        if not body:
            continue
        # Skip heading-only parents (e.g. "Controller Module Operations" with
        # no body before the first child). Children already carry the parent
        # trail in their title; packing a 5-token title wastes budget.
        if _HEADING_RE.match(body.splitlines()[0] if body.splitlines() else "") and not _body_after_heading(body):
            continue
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
            )
        )
    return chunks


def _visible_text(node) -> str:
    from bs4 import NavigableString, Tag

    parts: list[str] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            if child.name in {"script", "style", "nav"}:
                continue
            if child.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                continue
            if child.name == "br":
                parts.append("\n")
            elif child.name in {"p", "li", "tr", "div", "pre", "table", "section"}:
                parts.append("\n" + _visible_text(child) + "\n")
            else:
                parts.append(_visible_text(child))
    return unescape(re.sub(r"\n{3,}", "\n\n", "".join(parts)))


def chunk_html(path: Path, rel_path: str, source_type: str = "spec") -> list[Chunk]:
    from bs4 import BeautifulSoup, Tag

    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style", "nav"]):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup

    headings = root.find_all(re.compile(r"^h[1-6]$")) if isinstance(root, Tag) else []
    if not headings:
        text = _visible_text(root).strip()
        pieces = _split_oversized(text, 1, path.stem)
        chunks = []
        for idx, (title, start, end, body) in enumerate(pieces):
            if body:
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
                    )
                )
        return chunks

    chunks: list[Chunk] = []
    idx = 0
    for i, heading in enumerate(headings):
        level = int(heading.name[1])
        title = heading.get_text(" ", strip=True)
        collected: list[str] = [title]
        for sib in heading.next_siblings:
            if isinstance(sib, Tag) and re.match(r"^h[1-6]$", sib.name or ""):
                if int(sib.name[1]) <= level:
                    break
                # lower heading will be its own section
                if int(sib.name[1]) == level + 0:
                    break
                if int(sib.name[1]) <= level:
                    break
                # stop at any heading (each heading starts a section)
                break
            if isinstance(sib, Tag):
                collected.append(_visible_text(sib))
            else:
                collected.append(str(sib))
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(collected)).strip()
        for title2, start, end, piece in _split_oversized(body, i + 1, title):
            if not piece:
                continue
            chunks.append(
                Chunk(
                    chunk_id=f"{rel_path}:{idx}",
                    source_type=source_type,
                    path=rel_path,
                    title=title2,
                    start_line=start,
                    end_line=end,
                    text=piece,
                    tokens=estimate_tokens(piece),
                )
            )
            idx += 1
    return chunks
