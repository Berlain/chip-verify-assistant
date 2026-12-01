"""HTML spec ingest: encoding detection, structure, and source-line citations."""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

from .chunk import Chunk, estimate_tokens

# Same limits as markdown ingest (docs._split_oversized).
_MAX_CHARS = 3500

_HEADING_TAG_RE = re.compile(
    r"<h([1-6])\b[^>]*>((?:.|\n)*?)</h\1\s*>",
    re.IGNORECASE,
)

_TOC_STEMS = {
    "toc",
    "index",
    "contents",
    "content",
    "catalog",
    "directory",
    "sitemap",
    "nav",
    "menu",
    "outline",
    "目录",
    "首页",
    "索引",
    "目录页",
}

_CHARSET_ALIASES = {
    "utf8": "utf-8",
    "utf-8": "utf-8",
    "utf-8-sig": "utf-8-sig",
    "gb2312": "gb18030",
    "gb-2312": "gb18030",
    "gb_2312": "gb18030",
    "gb_2312-80": "gb18030",
    "csiso58gb231280": "gb18030",
    "chinese": "gb18030",
    "cngb": "gb18030",
    "hz-gb-2312": "gb18030",
    "gbk": "gbk",
    "windows-936": "gbk",
    "cp936": "gbk",
    "ms936": "gbk",
    "x-gbk": "gbk",
    "gb18030": "gb18030",
    "gb18030-2000": "gb18030",
    "big5": "big5",
    "big5-hkscs": "big5hkscs",
    "cn-big5": "big5",
    "csbig5": "big5",
    "iso-8859-1": "latin-1",
    "iso8859-1": "latin-1",
    "iso-8859-15": "iso-8859-15",
    "windows-1252": "cp1252",
    "ascii": "utf-8",
    "us-ascii": "utf-8",
}

_BOM_ENCODINGS: list[tuple[bytes, str]] = [
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
]

# After BOM and any declared charset, try these in order. latin-1 is last (never fails).
_FALLBACKS = ("utf-8", "gb18030", "gbk", "big5", "utf-16", "cp1252", "latin-1")

# Underscore and hyphen count as separators so help-center classes such as
# `wh_publication_toc` or `edit-link` are detected; a bare word-boundary
# misses those names because `_` is a word character.
_CHROME_RE = re.compile(
    r"(?:^|[^a-z0-9])(toc|sidebar|nav-menu|navigation|site-nav|"
    r"table-of-contents|breadcrumb|menu-bar|edit-link|edit_link|"
    r"visually-hidden|sr-only|skip-link|skip_link|jump_to_content|"
    r"jump-to-content)(?:[^a-z0-9]|$)",
    re.IGNORECASE,
)


def _normalize_charset(name: str) -> str:
    key = name.strip().lower().replace("_", "-")
    return _CHARSET_ALIASES.get(key, name.strip())


def _sniff_declared_charset(head: bytes) -> str | None:
    text = head.decode("latin-1", errors="replace")
    m = re.search(r"<\?xml\b[^>]*\bencoding\s*=\s*['\"]\s*([a-zA-Z0-9._-]+)", text, re.I)
    if m:
        return m.group(1)
    m = re.search(r"<meta\b[^>]*?\bcharset\s*=\s*['\"]?\s*([a-zA-Z0-9._-]+)", text, re.I)
    if m:
        return m.group(1)
    for meta in re.finditer(r"<meta\b([^>]*)>", text, re.I):
        attrs = meta.group(1)
        http_equiv = re.search(r"http-equiv\s*=\s*['\"]?\s*content-type\b", attrs, re.I)
        charset = re.search(r"charset\s*=\s*['\"]?\s*([a-zA-Z0-9._-]+)", attrs, re.I)
        if charset and (http_equiv or re.search(r"text/html", attrs, re.I)):
            return charset.group(1)
    return None


def _decode_candidates(data: bytes) -> list[str]:
    candidates: list[str] = []
    declared = _sniff_declared_charset(data[:8192])
    if declared:
        enc = _normalize_charset(declared)
        candidates.append(enc)
        if enc == "gbk":
            candidates.append("gb18030")
        elif enc == "gb18030":
            candidates.append("gbk")
    for enc in _FALLBACKS:
        if enc not in candidates:
            candidates.append(enc)
    return candidates


def read_html_bytes(data: bytes) -> tuple[str, str]:
    """Decode HTML bytes. Returns (text, encoding_used).

    Order: BOM, declared charset (meta charset / http-equiv / XML), then
    utf-8, gb18030, gbk, big5, utf-16, cp1252, latin-1. gb2312 is treated
    as gb18030. Decoding is strict until the final latin-1 fallback.
    """
    for bom, enc in _BOM_ENCODINGS:
        if data.startswith(bom):
            try:
                return data.decode(enc), enc
            except UnicodeDecodeError:
                break
    tried: set[str] = set()
    for enc in _decode_candidates(data):
        if enc in tried:
            continue
        tried.add(enc)
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8-replace"


def read_html_text(path: Path) -> tuple[str, str]:
    """Decode an HTML file. Returns (text, encoding_used)."""
    return read_html_bytes(Path(path).read_bytes())


def _line_at(text: str, offset: int) -> int:
    """1-based source line of offset.

    ``str.splitlines()`` drops a trailing newline, so a tag that starts a
    line would otherwise be reported one line early.
    """
    if offset <= 0:
        return 1
    return text[:offset].count("\n") + 1


def _line_count(text: str) -> int:
    if not text:
        return 1
    n = len(text.splitlines())
    if text.endswith("\n") or text.endswith("\r"):
        return max(n, 1)
    return max(n, 1)


def _norm_title(s: str) -> str:
    return re.sub(r"\s+", " ", unescape(s or "")).strip().casefold()


def _titles_match(a: str, b: str) -> bool:
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    # Soup get_text(" ") may insert spaces around inline spans that
    # raw tag-stripping does not; compare compact forms too.
    ca, cb = re.sub(r"\s+", "", na), re.sub(r"\s+", "", nb)
    return bool(ca) and bool(cb) and (ca == cb or ca in cb or cb in ca)


def _image_label(tag) -> str:
    """Visible stand-in for an <img>: alt/title, else the source basename."""
    if tag is None or getattr(tag, "attrs", None) is None:
        return ""
    alt = (tag.get("alt") or tag.get("title") or "").strip()
    if alt:
        return alt
    src = (tag.get("src") or "").strip().split("?", 1)[0].rstrip("/")
    name = src.split("/")[-1] if src else ""
    return f"[image: {name}]" if name else ""


def _make_soup(html: str):
    from bs4 import BeautifulSoup

    try:
        import lxml  # noqa: F401

        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def _is_chrome(tag) -> bool:
    # Decomposed descendants are still in a precomputed find_all() list;
    # their attrs are gone, so they must be skipped.
    if tag is None or getattr(tag, "decomposed", False):
        return False
    if getattr(tag, "attrs", None) is None:
        return False
    name = (tag.name or "").lower()
    if name in {"nav", "header", "footer", "aside"}:
        return True
    role = (tag.get("role") or "").lower()
    if role in {"navigation", "banner", "contentinfo", "complementary", "search"}:
        return True
    blob = " ".join([tag.get("id") or "", " ".join(tag.get("class") or [])])
    return bool(_CHROME_RE.search(blob))


def _drop_always(soup) -> None:
    for tag in soup(["script", "style", "template", "noscript"]):
        tag.decompose()


def _drop_chrome(soup) -> None:
    to_drop = []
    for tag in list(soup.find_all(True)):
        if getattr(tag, "decomposed", False) or getattr(tag, "attrs", None) is None:
            continue
        if _is_chrome(tag):
            to_drop.append(tag)
    for tag in to_drop:
        if not getattr(tag, "decomposed", False):
            tag.decompose()


def _cell_text(cell) -> str:
    from bs4 import NavigableString, Tag

    parts: list[str] = []
    for child in cell.children:
        if isinstance(child, Tag) and child.name == "table":
            nested = _table_text(child).replace("\n", " ; ")
            parts.append("[ " + nested + " ]")
        elif isinstance(child, Tag):
            parts.append(child.get_text(" ", strip=True))
        elif isinstance(child, NavigableString):
            parts.append(str(child))
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _direct_rows(table):
    from bs4 import Tag

    rows = []
    for child in table.children:
        if not isinstance(child, Tag):
            continue
        if child.name == "tr":
            rows.append(child)
        elif child.name in {"thead", "tbody", "tfoot"}:
            for tr in child.find_all("tr", recursive=False):
                rows.append(tr)
    return rows


def _table_text(table) -> str:
    from bs4 import Tag

    lines: list[str] = []
    for tr in _direct_rows(table):
        cells: list[str] = []
        for c in tr.children:
            if isinstance(c, Tag) and c.name in {"th", "td"}:
                cells.append(_cell_text(c))
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _drop_document_chrome(soup) -> None:
    """Remove doctype, comments, and <head> chrome so they are not ingested as body."""
    from bs4 import Comment, Doctype

    for child in list(getattr(soup, "children", [])):
        if isinstance(child, (Comment, Doctype)):
            child.extract()
    for tag in list(soup.find_all(["head", "title", "meta", "link"])):
        tag.decompose()


def _visible_text(node) -> str:
    from bs4 import Comment, Doctype, NavigableString, Tag

    parts: list[str] = []
    for child in getattr(node, "children", []):
        if isinstance(child, (Comment, Doctype)):
            continue
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            if child.name in {"script", "style", "nav", "template", "noscript", "head", "title", "meta", "link"}:
                continue
            if child.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                continue
            if child.name == "br":
                parts.append("\n")
            elif child.name == "img":
                label = _image_label(child)
                if label:
                    parts.append(label)
            elif child.name == "table":
                parts.append("\n" + _table_text(child) + "\n")
            elif child.name in {
                "p",
                "li",
                "div",
                "pre",
                "section",
                "article",
                "blockquote",
                "ul",
                "ol",
                "dl",
                "dt",
                "dd",
                "figure",
                "figcaption",
            }:
                parts.append("\n" + _visible_text(child) + "\n")
            else:
                parts.append(_visible_text(child))
    text = unescape("".join(parts))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def _is_toc_filename(path: Path) -> bool:
    stem = path.stem.lower()
    if stem in _TOC_STEMS:
        return True
    return stem.endswith("_toc") or stem.endswith("-toc") or stem.startswith("toc_")


def _is_toc_page(path: Path, root) -> bool:
    if root is None:
        return False
    links = root.find_all("a") if hasattr(root, "find_all") else []
    link_texts = [a.get_text(" ", strip=True) for a in links]
    n_links = sum(1 for t in link_texts if t)
    link_chars = sum(len(t) for t in link_texts if t)
    visible = re.sub(r"\s+", " ", root.get_text(" ", strip=True) or "")
    vis_chars = max(len(visible), 1)
    ratio = link_chars / vis_chars
    if n_links >= 3 and ratio >= 0.62:
        return True
    if _is_toc_filename(path) and n_links >= 3 and ratio >= 0.40:
        return True
    return False


def _page_title(soup, fallback: str) -> str:
    if soup.title and soup.title.get_text(strip=True):
        return re.sub(r"\s+", " ", soup.title.get_text(" ", strip=True))
    h = soup.find(re.compile(r"^h[1-6]$"))
    if h and h.get_text(strip=True):
        return re.sub(r"\s+", " ", h.get_text(" ", strip=True))
    return fallback


def _content_root(soup):
    from bs4 import Tag

    root = soup.find("main") or soup.find("article") or soup.body or soup
    return root if isinstance(root, Tag) else soup


def _heading_spans(html: str, titles_and_levels: list[tuple[int, str]]) -> list[tuple[int, int, int]]:
    """Locate each soup heading in the original source.

    Returns a list of (start_offset, start_line, tag_end_offset) aligned with
    titles_and_levels. Missing headings get a (-1, 0, -1) placeholder.
    """
    spans: list[tuple[int, int, int]] = []
    from_pos = 0
    for level, title in titles_and_levels:
        found: tuple[int, int, int] | None = None
        for m in _HEADING_TAG_RE.finditer(html, from_pos):
            if int(m.group(1)) != level:
                continue
            # Replace tags with spaces so inline <span> text matches soup.
            inner = unescape(re.sub(r"<[^>]+>", " ", m.group(2)))
            inner = re.sub(r"\s+", " ", inner).strip()
            if _titles_match(inner, title):
                found = (m.start(), _line_at(html, m.start()), m.end())
                from_pos = m.start() + 1
                break
        spans.append(found if found else (-1, 0, -1))
    return spans


def _is_heading_only(title: str, body: str) -> bool:
    lines = [ln.strip() for ln in (body or "").splitlines() if ln.strip()]
    if not lines:
        return True
    rest = lines[:]
    if rest and _titles_match(rest[0], title):
        rest = rest[1:]
    return not rest


_BOILERPLATE_PREAMBLE_RE = re.compile(
    r"^(skip to(?: main)? content|jump to(?: main)? content|"
    r"跳转到?(?:主要)?内容)$",
    re.IGNORECASE,
)


def _is_boilerplate_preamble(text: str) -> bool:
    """Skip-link / empty chrome left in the source before the first heading."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return True
    return bool(_BOILERPLATE_PREAMBLE_RE.match(t))


def _section_pieces(
    text: str, src_start: int, src_end: int, base_title: str
) -> list[tuple[str, int, int, str, str]]:
    """Split oversized extracted text but keep the HTML source span.

    line_map is 'source' when the chunk is the whole section, or 'section'
    when a long section was split: start-end still names the parent heading
    range in the original HTML, not the extracted fragment's lines.
    """
    body = (text or "").strip()
    if not body:
        return []
    if len(body) <= _MAX_CHARS:
        return [(base_title, src_start, src_end, body, "source")]
    # Character-budget splits; citations stay on the parent source span.
    pieces: list[tuple[str, int, int, str, str]] = []
    buf: list[str] = []
    char_count = 0
    part = 1
    for line in body.splitlines():
        buf.append(line)
        char_count += len(line) + 1
        if char_count >= _MAX_CHARS:
            piece = "\n".join(buf).strip()
            title = f"{base_title} ({part})" if base_title else f"part {part}"
            if piece:
                pieces.append((title, src_start, src_end, piece, "section"))
            overlap: list[str] = []
            o = 0
            for prev in reversed(buf):
                overlap.insert(0, prev)
                o += len(prev) + 1
                if o >= 400:
                    break
            buf = overlap
            char_count = sum(len(x) + 1 for x in buf)
            part += 1
    if buf:
        piece = "\n".join(buf).strip()
        if piece:
            title = f"{base_title} ({part})" if part > 1 and base_title else base_title
            pieces.append((title, src_start, src_end, piece, "section"))
    return pieces


def _toc_chunk(
    path: Path,
    rel_path: str,
    source_type: str,
    soup,
    html: str,
    encoding: str,
) -> list[Chunk]:
    from bs4 import Tag

    root = _content_root(soup)
    title = _page_title(soup, path.stem)
    links = root.find_all("a") if isinstance(root, Tag) else []
    lines = [f"Directory / table of contents: {title}", ""]
    for a in links:
        text = a.get_text(" ", strip=True)
        if not text:
            continue
        href = (a.get("href") or "").strip()
        lines.append(f"- {text} ({href})" if href else f"- {text}")
    body = "\n".join(lines).strip()
    nlines = _line_count(html)
    extras = {
        "page_kind": "toc",
        "encoding": encoding,
        "line_map": "source",
    }
    return [
        Chunk(
            chunk_id=f"{rel_path}:0",
            source_type=source_type,
            path=rel_path,
            title=f"Directory page: {title}",
            start_line=1,
            end_line=nlines,
            text=body,
            tokens=estimate_tokens(body),
            extras=extras,
        )
    ]


def _body_from_slice(slice_html: str, title: str) -> str:
    soup = _make_soup(slice_html)
    _drop_always(soup)
    _drop_document_chrome(soup)
    _drop_chrome(soup)
    first = soup.find(re.compile(r"^h[1-6]$"))
    if first and _titles_match(first.get_text(" ", strip=True), title):
        first.decompose()
    text = _visible_text(soup)
    if text:
        return re.sub(r"\n{3,}", "\n\n", f"{title}\n{text}").strip()
    return title


def chunk_html(path: Path, rel_path: str, source_type: str = "spec") -> list[Chunk]:
    """Chunk an HTML spec into cited sections.

    Citations use the heading-to-next-heading line range in the original
    HTML source when the heading tag can be located. Oversized splits inherit
    that parent span (extras['line_map'] == 'section') and are not 1:1 with
    extracted text lines.
    """
    path = Path(path)
    html, encoding = read_html_text(path)
    nlines = _line_count(html)
    soup = _make_soup(html)
    _drop_always(soup)
    root = _content_root(soup)

    if _is_toc_page(path, root):
        return _toc_chunk(path, rel_path, source_type, soup, html, encoding)

    _drop_chrome(soup)
    root = _content_root(soup)
    headings = root.find_all(re.compile(r"^h[1-6]$")) if root is not None else []

    def emit(
        title: str,
        start: int,
        end: int,
        body: str,
        line_map: str,
        page_kind: str,
        idx: int,
    ) -> Chunk:
        start = max(1, start)
        end = max(start, end)
        return Chunk(
            chunk_id=f"{rel_path}:{idx}",
            source_type=source_type,
            path=rel_path,
            title=title,
            start_line=start,
            end_line=end,
            text=body,
            tokens=estimate_tokens(body),
            extras={
                "page_kind": page_kind,
                "encoding": encoding,
                "line_map": line_map,
            },
        )

    if not headings:
        text = _visible_text(root).strip() or _page_title(soup, path.stem)
        title = _page_title(soup, path.stem)
        chunks: list[Chunk] = []
        for i, (t, start, end, body, line_map) in enumerate(
            _section_pieces(text if text else title, 1, nlines, title)
        ):
            if body:
                chunks.append(emit(t, start, end, body, line_map, "article", i))
        return chunks

    titles_levels = [(int(h.name[1]), h.get_text(" ", strip=True)) for h in headings]
    spans = _heading_spans(html, titles_levels)

    # Preamble (text before the first heading) if it has useful body.
    sections: list[tuple[str, int, int, str, str]] = []
    first_line = spans[0][1] if spans and spans[0][1] else 1
    if first_line > 1:
        pre_html = html[: spans[0][0]] if spans and spans[0][0] >= 0 else ""
        if pre_html:
            pre_soup = _make_soup(pre_html)
            _drop_always(pre_soup)
            _drop_document_chrome(pre_soup)
            _drop_chrome(pre_soup)
            pre_text = _visible_text(pre_soup).strip()
            page_title = _page_title(soup, path.stem)
            # Skip title-only / chrome-only preambles (e.g. <title> before the first h1).
            if (
                pre_text
                and not _is_heading_only(page_title, pre_text)
                and not _titles_match(pre_text, page_title)
                and not _is_boilerplate_preamble(pre_text)
            ):
                sections.extend(_section_pieces(pre_text, 1, first_line - 1, path.stem))

    stack: list[tuple[int, str]] = []
    for i, heading in enumerate(headings):
        level = int(heading.name[1])
        title = heading.get_text(" ", strip=True)
        while stack and stack[-1][0] >= level:
            stack.pop()
        trail = [t for _, t in stack] + [title]
        full_title = " > ".join(trail)
        stack.append((level, title))

        start_off, start_line, _tag_end = spans[i]
        if i + 1 < len(spans) and spans[i + 1][1]:
            end_line = max(start_line or 1, spans[i + 1][1] - 1)
            end_off = spans[i + 1][0]
        else:
            end_line = nlines
            end_off = len(html)
        if not start_line:
            # Could not locate the tag; cite a conservative file span and
            # extract via document order from the soup heading.
            start_line = 1 if i == 0 else (sections[-1][2] if sections else 1)
            end_line = nlines
            body = _body_from_heading_siblings(heading, title)
            line_map_hint = "approximate"
        else:
            slice_html = html[start_off:end_off] if start_off >= 0 else ""
            body = _body_from_slice(slice_html, title) if slice_html else _body_from_heading_siblings(
                heading, title
            )
            line_map_hint = "source"

        if _is_heading_only(title, body):
            continue
        pieces = _section_pieces(body, start_line, end_line, full_title)
        for t, s, e, piece, line_map in pieces:
            # If we could not pin the heading, keep the approximate flag.
            lm = line_map if line_map_hint == "source" else "approximate"
            sections.append((t, s, e, piece, lm))

    chunks: list[Chunk] = []
    for idx, (title, start, end, body, line_map) in enumerate(sections):
        if not body:
            continue
        chunks.append(emit(title, start, end, body, line_map, "article", idx))
    if chunks:
        return chunks
    # Title-only topic pages (empty body, or figure-only sections that
    # still collapsed) should remain in the index and be searchable.
    title = _page_title(soup, path.stem)
    start, end, line_map = 1, nlines, "source"
    if spans and spans[0][1]:
        start = spans[0][1]
        end = nlines
        line_map = "source"
    body = title
    return [emit(title, start, end, body, line_map, "article", 0)]


def _body_from_heading_siblings(heading, title: str) -> str:
    from bs4 import Tag

    collected: list[str] = [title]
    for sib in heading.next_siblings:
        if isinstance(sib, Tag) and re.match(r"^h[1-6]$", sib.name or ""):
            break
        if isinstance(sib, Tag):
            collected.append(_visible_text(sib))
        else:
            collected.append(str(sib))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(collected)).strip()
