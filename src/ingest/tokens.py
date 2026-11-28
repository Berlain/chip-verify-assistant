"""Shared lexical tokens, light stemming, and title/path boosts.

Used by chunk search and verification-memory search so stretch/stretching
(and similar variants) can match in both retrieved context and packed memory.
"""

from __future__ import annotations

import re
from pathlib import Path

_TOKEN_RE = re.compile(r"\w+|[^\s\w]", re.UNICODE)

# Conservative: only strip a suffix when the remainder stays a plausible stem.
_MIN_STEM = 4


def stem_token(token: str) -> str:
    """Very small English stemmer aimed at verification prose, not a full Snowball."""
    tok = (token or "").lower()
    if len(tok) <= _MIN_STEM:
        return tok
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-3] + "y"
    if tok.endswith("ing") and len(tok) - 3 >= _MIN_STEM:
        return tok[:-3]
    if tok.endswith("ed") and len(tok) - 2 >= _MIN_STEM:
        return tok[:-2]
    if tok.endswith("es") and len(tok) - 2 >= _MIN_STEM and not tok.endswith("sses"):
        return tok[:-2]
    if (
        tok.endswith("s")
        and not tok.endswith(("ss", "us", "is", "os"))
        and len(tok) - 1 >= _MIN_STEM
    ):
        return tok[:-1]
    return tok


def _raw_word_tokens(text: str) -> list[str]:
    out: list[str] = []
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if tok.isalnum() or tok[:1].isalpha() or tok[:1] == "_":
            out.append(tok)
    return out


def _parts(token: str) -> list[str]:
    if "_" not in token:
        return []
    return [part for part in token.split("_") if part and (part.isalnum() or part[:1].isalpha())]


def expand_token(token: str) -> list[str]:
    """Original token, underscore parts, and stems of each."""
    seen: set[str] = set()
    out: list[str] = []

    def add(item: str) -> None:
        item = (item or "").lower()
        if not item or item in seen:
            return
        seen.add(item)
        out.append(item)

    add(token)
    add(stem_token(token))
    for part in _parts(token):
        add(part)
        add(stem_token(part))
    return out


def index_tokens(text: str) -> list[str]:
    """Tokens written into a BM25 posting list (originals + parts + stems)."""
    out: list[str] = []
    for tok in _raw_word_tokens(text):
        out.extend(expand_token(tok))
    return out


def query_terms(query: str) -> list[str]:
    """Expanded query terms, de-duplicated, order preserved."""
    seen: set[str] = set()
    out: list[str] = []
    for tok in _raw_word_tokens(query):
        for item in expand_token(tok):
            if item not in seen:
                seen.add(item)
                out.append(item)
    return out


# Small additive boosts on top of BM25, not a ranking overhaul.
TITLE_PHRASE_BOOST = 2.5
TITLE_STEM_PHRASE_BOOST = 1.5
TITLE_TERM_BOOST = 0.8
TITLE_MULTI_TERM_BOOST = 2.0
PATH_TERM_BOOST = 0.45
# Extra weight when the leaf heading (last " > " segment) is about the query.
LEAF_QUERY_BOOST = 2.5
LEAF_COMPOUND_BOOST = 1.5
_LEAF_COMPANIONS = frozenset({"timeout", "control", "handling", "nack", "stretch", "halt"})
_STOP = frozenset({"the", "a", "an", "or", "and", "of", "to", "in", "on", "for", "by", "with"})


def title_boost(title: str, query: str) -> float:
    """Boost chunks/items whose heading matches the query (including stems)."""
    if not title or not (query or "").strip():
        return 0.0
    title_l = title.lower()
    title_toks = set(index_tokens(title))
    raw = _raw_word_tokens(query)
    expanded = query_terms(query)
    boost = 0.0
    phrase = " ".join(raw)
    if phrase and phrase in title_l:
        boost += TITLE_PHRASE_BOOST
    else:
        stemmed_title = " ".join(stem_token(t) for t in _raw_word_tokens(title))
        stemmed_query = " ".join(stem_token(t) for t in raw)
        if stemmed_query and stemmed_query in stemmed_title:
            boost += TITLE_STEM_PHRASE_BOOST
    matched = 0
    seen: set[str] = set()
    for term in expanded:
        if not term or term in seen:
            continue
        seen.add(term)
        if term in title_l or term in title_toks:
            boost += TITLE_TERM_BOOST
            matched += 1
    if matched >= 2:
        boost += TITLE_MULTI_TERM_BOOST
    # Leaf heading (e.g. "Bus Timeout or Stretch Timeout") is a stronger cue
    # than a parent trail that merely mentions the same words.
    leaf = title.split(">")[-1].strip() if title else ""
    if leaf:
        leaf_stems = {stem_token(t) for t in _raw_word_tokens(leaf)} - _STOP
        query_stems = {stem_token(t) for t in raw} - _STOP
        overlap = leaf_stems & query_stems
        if overlap:
            boost += LEAF_QUERY_BOOST
            if len(leaf_stems & (query_stems | _LEAF_COMPANIONS)) >= 2:
                boost += LEAF_COMPOUND_BOOST
    return boost


def path_boost(path: str, query: str) -> float:
    """Boost when query stems appear in the file name or path."""
    if not path or not (query or "").strip():
        return 0.0
    name = Path(path).name
    toks = set(index_tokens(f"{name} {path}"))
    boost = 0.0
    seen: set[str] = set()
    for term in query_terms(query):
        if not term or term in seen:
            continue
        seen.add(term)
        if term in toks or term in name.lower():
            boost += PATH_TERM_BOOST
    return boost
