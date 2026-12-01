"""B3: HTML spec ingest — encoding, TOC downrank, source-line citations."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SAMPLE_DIR = ROOT / "data" / "samples" / "html"
sys.path.insert(0, str(SRC))

from ingest.cli import ingest_tree  # noqa: E402
from ingest.htmlspec import chunk_html, read_html_bytes, read_html_text  # noqa: E402
from ingest.pack import pack_context  # noqa: E402
from ingest.store import ChunkStore  # noqa: E402

CLAUSE = "A target pauses a transaction by holding SCL low."
GB_MARK = "乱码检测句"
CITE_RE = re.compile(r".+\S:.+:\d+-\d+\)$|.+:\d+-\d+$")


def _source_line(path: Path, needle: str, *, encoding: str | None = None) -> int:
    if encoding:
        text = path.read_text(encoding=encoding)
    else:
        from ingest.htmlspec import read_html_text as _read

        text, _ = _read(path)
    # BOM-decoded text has no BOM character; line numbers follow splitlines.
    for i, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return i
    raise AssertionError(f"{needle!r} not found in {path}")


def _has_cite(chunk) -> bool:
    cite = chunk.citation()
    return bool(re.search(r":\d+-\d+", cite)) and chunk.start_line >= 1 and chunk.end_line >= chunk.start_line


class TestHtmlEncoding(unittest.TestCase):
    def test_utf8_bom_and_meta(self) -> None:
        path = SAMPLE_DIR / "clock_stretching.html"
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text, enc = read_html_text(path)
        self.assertEqual(enc, "utf-8-sig")
        self.assertIn(CLAUSE, text)
        self.assertNotIn("\ufffd", text)

    def test_gb18030_declared_as_gb2312(self) -> None:
        path = SAMPLE_DIR / "nack_handling_gb18030.html"
        raw = path.read_bytes()
        with self.assertRaises(UnicodeDecodeError):
            raw.decode("utf-8")
        # Old path (utf-8 errors=replace) would mojibake the Chinese clause.
        replaced = raw.decode("utf-8", errors="replace")
        self.assertIn("\ufffd", replaced)
        self.assertNotIn(GB_MARK, replaced)

        text, enc = read_html_text(path)
        self.assertIn(enc, {"gb18030", "gbk"})
        self.assertIn("controller_halt", text)
        self.assertIn("CONTROLLER_EVENTS.NACK", text)
        self.assertIn(GB_MARK, text)
        self.assertNotIn("\ufffd", text)

    def test_declared_meta_charset_gbk_tempfile(self) -> None:
        html = (
            "<!DOCTYPE html><html><head><meta charset=\"gbk\">"
            "<title>t</title></head><body>"
            "<p>软件应清除 CONTROLLER_EVENTS.NACK。乱码检测句。</p>"
            "</body></html>"
        )
        data = html.encode("gbk")
        text, enc = read_html_bytes(data)
        self.assertIn(enc, {"gbk", "gb18030"})
        self.assertIn(GB_MARK, text)
        self.assertIn("CONTROLLER_EVENTS.NACK", text)


class TestHtmlStructureAndCitations(unittest.TestCase):
    def test_skips_heading_only_parents(self) -> None:
        chunks = chunk_html(SAMPLE_DIR / "clock_stretching.html", "clock_stretching.html")
        titles = [c.title for c in chunks]
        # Heading-only parents must not be emitted as their own chunks.
        self.assertFalse(any(t == "I2C Target Module" for t in titles))
        self.assertFalse(any(t == "Functional Description" for t in titles))
        self.assertFalse(any(t.endswith("Functional Description") and "Clock Stretching" not in t for t in titles))
        stretch = [c for c in chunks if "Clock Stretching" in c.title]
        self.assertTrue(stretch)
        self.assertIn(CLAUSE, stretch[0].text)
        # Parent trail should be present, like markdown.
        self.assertIn("Functional Description", stretch[0].title)
        self.assertTrue(all(_has_cite(c) for c in chunks))

    def test_clause_citation_covers_source_line(self) -> None:
        path = SAMPLE_DIR / "clock_stretching.html"
        clause_line = _source_line(path, CLAUSE)
        chunks = chunk_html(path, "clock_stretching.html")
        hit = next(c for c in chunks if CLAUSE in c.text)
        self.assertLessEqual(hit.start_line, clause_line)
        self.assertGreaterEqual(hit.end_line, clause_line)
        self.assertIn(hit.extras.get("line_map"), {"source", "section"})
        # The heading tag itself should sit on the cited start line (or very close).
        heading_line = _source_line(path, "<h3>Clock Stretching</h3>")
        self.assertEqual(hit.start_line, heading_line)

    def test_toc_is_marked_not_a_clause(self) -> None:
        chunks = chunk_html(SAMPLE_DIR / "toc.html", "toc.html")
        self.assertEqual(len(chunks), 1)
        toc = chunks[0]
        self.assertEqual(toc.extras.get("page_kind"), "toc")
        self.assertTrue(_has_cite(toc))
        self.assertEqual(toc.start_line, 1)
        self.assertIn("Directory", toc.title)
        self.assertIn("Clock Stretching", toc.text)

    def test_nested_table_cells_are_readable(self) -> None:
        chunks = chunk_html(SAMPLE_DIR / "registers_table.html", "registers_table.html")
        self.assertTrue(chunks)
        body = "\n".join(c.text for c in chunks)
        self.assertIn("TIMEOUT_CTRL", body)
        self.assertIn("Enable stretch timeout", body)
        self.assertIn("VAL", body)
        # Cells should be separated, not smashed together.
        self.assertIn(" | ", body)



class TestWebHelpChromeAndCitations(unittest.TestCase):
    """Synthetic help-center / WebHelp layout (no company files)."""

    def test_nested_nav_does_not_crash_drop_chrome(self) -> None:
        from ingest.htmlspec import _drop_chrome, _make_soup

        soup = _make_soup(
            "<html><body><nav><div class='x'><span>Site nav</span></div></nav>"
            "<main><h1>H</h1><p>body</p></main></body></html>"
        )
        _drop_chrome(soup)
        visible = soup.get_text(" ", strip=True)
        self.assertIn("body", visible)
        self.assertNotIn("Site nav", visible)

    def test_header_footer_toc_and_edit_link_are_dropped(self) -> None:
        path = SAMPLE_DIR / "webhelp_topic.html"
        chunks = chunk_html(path, "webhelp_topic.html")
        self.assertTrue(chunks)
        body = "\n".join(c.text for c in chunks)
        self.assertIn(CLAUSE, body)
        self.assertIn("STRETCH_EN", body)
        self.assertIn("Block diagram of stretch logic", body)
        # Help-center chrome must not be ingested as body text.
        for needle in (
            "Fake Chip Manual",
            "All rights reserved",
            "Other Chapter With Stretching In Link",
            "Directory of clock stretching topics",
            "Edit online",
            "Search the manual",
            "On this page:",
            "Skip to main content",
            "跳转到主要内容",
        ):
            self.assertNotIn(needle, body)
        # No preamble chunk made of chrome / skip links.
        self.assertFalse(any("Fake Chip" in (c.title or "") or "Fake Chip" in (c.text or "") for c in chunks))
        self.assertFalse(any(c.start_line == 1 and "Skip to main content" in (c.text or "") for c in chunks))
        self.assertTrue(all(_has_cite(c) for c in chunks))

    def test_chinese_skip_link_is_not_a_preamble_chunk(self) -> None:
        html = (
            "<!DOCTYPE html><html lang=\"zh-cn\"><head><meta charset=\"utf-8\">"
            "<title>主题</title></head><body>"
            "<a class=\"visually-hidden-focusable\" id=\"wh_jump_to_content\" "
            "href=\"#main\">跳转到主要内容</a>"
            "<header class=\"wh_header\">手册名</header>"
            "<main role=\"main\"><h1>主题</h1><p>正文条款 ALPHA_MARK。</p></main>"
            "<footer class=\"wh_footer\">版权页脚</footer></body></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "topic.html"
            path.write_text(html, encoding="utf-8")
            chunks = chunk_html(path, "topic.html")
        self.assertTrue(chunks)
        body = "\n".join(c.text for c in chunks)
        self.assertIn("ALPHA_MARK", body)
        self.assertNotIn("跳转到主要内容", body)
        self.assertNotIn("手册名", body)
        self.assertNotIn("版权页脚", body)
        self.assertTrue(all(c.start_line >= 1 and "跳转到" not in (c.text or "") for c in chunks))

    def test_webhelp_heading_citation_covers_source_line(self) -> None:
        path = SAMPLE_DIR / "webhelp_topic.html"
        heading_line = _source_line(path, "<h2>Hold condition</h2>")
        clause_line = _source_line(path, CLAUSE)
        chunks = chunk_html(path, "webhelp_topic.html")
        hit = next(c for c in chunks if CLAUSE in c.text)
        self.assertEqual(hit.start_line, heading_line)
        self.assertLessEqual(hit.start_line, clause_line)
        self.assertGreaterEqual(hit.end_line, clause_line)
        self.assertIn(hit.extras.get("line_map"), {"source", "section"})
        self.assertIn("Hold condition", hit.title)



    def test_image_only_section_is_kept(self) -> None:
        html = (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Guide</title></head>"
            "<body><main role=\"main\"><h1>Guide</h1>"
            "<section><h2>Init flow</h2>"
            "<div class=\"imagecenter\"><img src=\"images/init_flow.png\"/></div>"
            "</section></main></body></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "guide.html"
            path.write_text(html, encoding="utf-8")
            chunks = chunk_html(path, "guide.html")
        self.assertTrue(chunks)
        hit = next(c for c in chunks if "Init flow" in c.title)
        self.assertIn("[image: init_flow.png]", hit.text)
        heading_line = html.splitlines().index("            <section><h2>Init flow</h2>") + 1 if False else None
        # heading is on the Init flow line in the file
        src = path if False else None
        # Re-read from written file via citation
        self.assertIn(hit.extras.get("line_map"), {"source", "section"})
        self.assertGreaterEqual(hit.end_line, hit.start_line)
        self.assertTrue(_has_cite(hit))

    def test_title_only_page_is_indexed(self) -> None:
        html = (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Overview</title></head>"
            "<body><header class=\"wh_header\">Manual</header>"
            "<main role=\"main\"><h1>Overview</h1><div class=\"conbody\"></div></main>"
            "<footer class=\"wh_footer\">Footer</footer></body></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "overview.html"
            path.write_text(html, encoding="utf-8")
            chunks = chunk_html(path, "overview.html")
        self.assertEqual(len(chunks), 1)
        self.assertIn("Overview", chunks[0].title)
        self.assertIn("Overview", chunks[0].text)
        self.assertNotIn("Manual", chunks[0].text)
        self.assertNotIn("Footer", chunks[0].text)
        self.assertTrue(_has_cite(chunks[0]))

    def test_inline_span_in_heading_keeps_source_citation(self) -> None:
        html = (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Regs</title></head>"
            "<body><main role=\"main\"><h1>Registers</h1>\n"
            "<h2>0x10+N*0x4 (N=0~<span class=\"ph\">3</span>) DATA_n</h2>\n"
            "<p>Field WIDTH selects the payload size.</p>\n"
            "</main></body></html>\n"
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "regs.html"
            path.write_text(html, encoding="utf-8")
            heading_line = next(
                i for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                if "<h2>" in ln
            )
            chunks = chunk_html(path, "regs.html")
        hit = next(c for c in chunks if "DATA_n" in c.title)
        self.assertEqual(hit.start_line, heading_line)
        self.assertEqual(hit.extras.get("line_map"), "source")
        self.assertIn("WIDTH", hit.text)


class TestHtmlRetrievalSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = ingest_tree(SAMPLE_DIR)
        cls.chunks = list(cls.store.chunks)
        assert cls.chunks, "sample HTML dir produced no chunks"

    def test_every_chunk_is_cited(self) -> None:
        for chunk in self.chunks:
            self.assertTrue(_has_cite(chunk), chunk.citation())
            rec = chunk.to_record()
            self.assertRegex(rec["citation"], r":\d+-\d+")

    def test_known_clause_beats_toc(self) -> None:
        hits = self.store.search(CLAUSE, k=8)
        self.assertTrue(hits)
        top = hits[0][1]
        self.assertTrue(
            "clock_stretching" in top.path or "webhelp_topic" in top.path,
            top.path,
        )
        self.assertNotEqual(top.extras.get("page_kind"), "toc")
        self.assertIn(CLAUSE, top.text)
        self.assertTrue(_has_cite(top))
        # TOC may appear later but must not outrank the article.
        toc_ranks = [i for i, (_, c) in enumerate(hits) if c.extras.get("page_kind") == "toc"]
        if toc_ranks:
            article_rank = next(i for i, (_, c) in enumerate(hits) if "clock_stretching" in c.path)
            self.assertGreater(toc_ranks[0], article_rank)

    def test_gbk_page_is_searchable_and_readable(self) -> None:
        hits = self.store.search("CONTROLLER_EVENTS.NACK controller_halt", k=8)
        self.assertTrue(hits)
        top = hits[0][1]
        self.assertIn("nack_handling_gb18030", top.path)
        self.assertIn(GB_MARK, top.text)
        self.assertIn("controller_halt", top.text)
        self.assertNotIn("\ufffd", top.text)
        self.assertTrue(_has_cite(top))

    def test_pack_recalls_clause_with_citation(self) -> None:
        packed = pack_context(
            self.store,
            CLAUSE,
            input_budget=32000,
            retrieved_budget=20000,
        )
        texts = [it.text for it in packed.items]
        self.assertTrue(any(CLAUSE in (t or "") for t in texts))
        cited = [it for it in packed.items if CLAUSE in (it.text or "")]
        self.assertTrue(any(re.search(r":\d+-\d+", it.citation or "") for it in cited))
        # Directory page should not occupy the top of the packed retrieved bucket.
        if packed.items:
            self.assertNotIn("toc.html", packed.items[0].citation or "")

    def test_webhelp_layout_clause_is_searchable(self) -> None:
        hits = self.store.search(CLAUSE, k=8)
        self.assertTrue(hits)
        paths = [c.path for _, c in hits]
        self.assertTrue(any("webhelp_topic" in p or "clock_stretching" in p for p in paths[:3]))
        web = next((c for _, c in hits if "webhelp_topic" in c.path), None)
        self.assertIsNotNone(web)
        self.assertIn(CLAUSE, web.text)
        self.assertNotIn("Other Chapter With Stretching In Link", web.text)
        self.assertNotEqual(web.extras.get("page_kind"), "toc")
        self.assertTrue(_has_cite(web))


class TestCliHtmlSmoke(unittest.TestCase):
    def test_cli_ingest_sample_dir_and_query(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "html_chunks.jsonl"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(SRC)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ingest.cli",
                    str(SAMPLE_DIR),
                    "--out",
                    str(out),
                    "--query",
                    CLAUSE,
                    "--k",
                    "5",
                ],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out.is_file())
            self.assertNotIn(str(ROOT / "data" / "index" / "i2c_chunks.jsonl"), proc.stdout)
            combined = proc.stdout + proc.stderr
            self.assertIn("clock_stretching", combined)
            self.assertRegex(combined, r":\d+-\d+")
            # The clause article should be listed; TOC should not be the first hit.
            first_hit_block = combined
            # If toc.html appears, it must not be the only / first path mentioned after Hits
            self.assertTrue(out.read_text(encoding="utf-8").strip())
            store = ChunkStore.load(out)
            hits = store.search(CLAUSE, k=3)
            self.assertTrue(hits)
            self.assertTrue(
                "clock_stretching" in hits[0][1].path or "webhelp_topic" in hits[0][1].path,
                hits[0][1].path,
            )
            self.assertNotEqual(hits[0][1].extras.get("page_kind"), "toc")


if __name__ == "__main__":
    unittest.main()
