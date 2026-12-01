"""Normalize a model-written smoke testbench so header includes are safe.

Reusable rule: a text `include that references identifiers from the enclosing
module must appear inside that module, after those identifiers are declared.
Required identifiers are derived from the included header (an "Assumes:" /
"Requires:" comment, or a conservative inference from posedge/negedge and
assignment LHS), not from a hard-coded clk / i2c_lite_bfm.svh list.

I2C-specific stimulus and the I2C smoke template live in the DUT profile
layer (autotb.py), not here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Backward-compatible name: the I2C teaching BFM's enclosing-scope signals.
# New code should call required_identifiers_for_header() instead.
REQUIRED_BFM_SIGNALS = ("clk", "rst_n", "scl_i", "sda_i", "sda_oe", "stretch_o")

BFM_HEADER = "i2c_lite_bfm.svh"  # legacy alias; not the only header we handle

_INCLUDE_LINE_RE = re.compile(
    r'^[ \t]*`include\s+"(?P<name>[^"]+\.(?:svh|vh))"[ \t]*',
    re.M,
)
_MODULE_START_RE = re.compile(r"(?m)^[ \t]*module\s+(\w+)\b")
_DECL_LINE_RE = re.compile(
    r"(?m)^[ \t]*(?:logic|wire|reg|bit|integer|int(?:[ \t]+unsigned)?|localparam|genvar)\b"
)
_BODY_CUT_RE = re.compile(
    r"(?m)^[ \t]*(?:initial|always_ff|always_comb|always_latch|always\b|task\b|function\b|assign\b)"
)
_SV_FENCE_RE = re.compile(
    r"```(?:systemverilog|verilog|sv|text)?[ \t]*\n([\s\S]*?)```",
    re.I,
)
_SIGNAL_NAME_RE = re.compile(r"\b([A-Za-z_]\w*)\b")
_ASSUMES_RE = re.compile(
    r"(?im)^\s*//\s*(?:Assumes|Requires)\s*:\s*(.+)$"
)
_POSEDGE_RE = re.compile(r"\b(?:posedge|negedge)\s+([A-Za-z_]\w*)")
_ASSIGN_LHS_RE = re.compile(r"(?m)^[ \t]*([A-Za-z_]\w*)[ \t]*(?:<=|=)")
_TASK_FN_RE = re.compile(
    r"\b(?:task|function)\s+(?:automatic\s+)?(?:\[[^\]]+\]\s*)?([A-Za-z_]\w*)"
)
_TASK_PORT_RE = re.compile(
    r"\b(?:input|output|inout)\s+(?:logic|wire|reg|bit)?\s*(?:\[[^\]]+\])?\s*([A-Za-z_]\w*)"
)
_LOCAL_DECL_RE = re.compile(
    r"\b(?:integer|int(?:[ \t]+unsigned)?|logic|reg|bit)\s+(?:\[[^\]]+\]\s*)?([A-Za-z_]\w*)"
)

_SV_KEYWORDS = {
    "always", "always_comb", "always_ff", "always_latch", "assign", "automatic",
    "begin", "bit", "byte", "case", "casex", "casez", "default", "else", "end",
    "endcase", "endfunction", "endmodule", "endtask", "for", "forever", "function",
    "genvar", "if", "ifdef", "ifndef", "include", "initial", "inout", "input",
    "int", "integer", "localparam", "logic", "module", "negedge", "or", "output",
    "parameter", "posedge", "reg", "repeat", "task", "typedef", "unique",
    "unsigned", "while", "wire", "endpackage", "package", "return", "void",
}

# Trailing English words often present in "Assumes: a, b exist in the module."
_ASSUMES_STOPWORDS = {
    "exist", "exists", "in", "the", "enclosing", "module", "scope", "and", "or",
    "must", "be", "declared", "from",
}


@dataclass
class HeaderContract:
    name: str
    path: Path | None
    required: tuple[str, ...]
    source: str  # "assumes-comment" | "inferred" | "unknown" | "missing"


@dataclass
class NormalizeResult:
    text: str
    changed: bool
    reason: str
    contracts: list[HeaderContract] = field(default_factory=list)


def extract_sv_source(raw: str) -> str:
    """Pull SystemVerilog out of a model reply, or return the raw text."""
    text = (raw or "").strip()
    if not text:
        return ""
    fences = [m.group(1).strip() for m in _SV_FENCE_RE.finditer(text)]
    for body in fences:
        if re.search(r"\bmodule\b", body):
            return body
    if fences:
        return fences[0]
    return text


def looks_like_testbench(text: str) -> bool:
    if not text or not re.search(r"\bmodule\b", text):
        return False
    return bool(
        re.search(r"\$display|\$finish|\$dumpfile|\$dumpvars", text)
        or re.search(r"\btb_generated_smoke\b", text)
    )


def default_header_dirs(root: Path | None = None) -> list[Path]:
    dirs: list[Path] = []
    if root is not None:
        dirs.append(Path(root) / "sim" / "tb")
        dirs.append(Path(root) / "tests" / "fixtures" / "opensim")
    else:
        try:
            from .paths import repo_root, sim_dir

            base = repo_root()
            dirs.append(sim_dir(base) / "tb")
            dirs.append(base / "tests" / "fixtures" / "opensim")
        except Exception:
            pass
    return [d for d in dirs if d.is_dir()]


def find_header(name: str, header_dirs: list[Path] | None = None) -> Path | None:
    for folder in header_dirs or default_header_dirs():
        cand = Path(folder) / name
        if cand.is_file():
            return cand
    return None


def required_identifiers_for_header(
    header_text: str,
    *,
    header_name: str = "",
) -> tuple[tuple[str, ...], str]:
    """Return (required identifiers, source) for a BFM/header body."""
    assumes = _required_from_assumes_comment(header_text)
    if assumes:
        return assumes, "assumes-comment"
    inferred = _infer_required_identifiers(header_text)
    if inferred:
        return inferred, "inferred"
    return tuple(), "unknown"


def _required_from_assumes_comment(text: str) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for m in _ASSUMES_RE.finditer(text or ""):
        blob = m.group(1)
        # Cut a trailing "exist in ..." sentence if present.
        blob = re.split(r"\bexist\b|\bexists\b", blob, maxsplit=1)[0]
        for ident in _SIGNAL_NAME_RE.findall(blob):
            if ident in _SV_KEYWORDS or ident in _ASSUMES_STOPWORDS:
                continue
            if ident not in seen:
                seen.add(ident)
                names.append(ident)
    return tuple(names)


def _declared_in_header(text: str) -> set[str]:
    declared: set[str] = set()
    for cre in (_TASK_FN_RE, _TASK_PORT_RE, _LOCAL_DECL_RE):
        declared.update(cre.findall(text or ""))
    return declared


def _infer_required_identifiers(header_text: str) -> tuple[str, ...]:
    """Conservative inference: clocks in posedge/negedge, plus assignment LHS
    that are not declared inside the header."""
    body = re.sub(r"/\*.*?\*/", "", header_text or "", flags=re.S)
    body = re.sub(r"//.*?$", "", body, flags=re.M)
    declared = _declared_in_header(body)
    names: list[str] = []
    seen: set[str] = set()

    def add(ident: str) -> None:
        if not ident or ident in _SV_KEYWORDS or ident in declared or ident in seen:
            return
        seen.add(ident)
        names.append(ident)

    for ident in _POSEDGE_RE.findall(body):
        add(ident)
    for ident in _ASSIGN_LHS_RE.findall(body):
        add(ident)
    return tuple(names)


def contract_for_include(
    name: str,
    *,
    header_dirs: list[Path] | None = None,
) -> HeaderContract:
    path = find_header(name, header_dirs)
    if path is None:
        return HeaderContract(name=name, path=None, required=tuple(), source="missing")
    text = path.read_text(encoding="utf-8")
    required, source = required_identifiers_for_header(text, header_name=name)
    return HeaderContract(name=name, path=path, required=required, source=source)


def _declared_signals(region: str) -> set[str]:
    names: set[str] = set()
    for line in region.splitlines():
        if not _DECL_LINE_RE.match(line):
            continue
        stripped = re.sub(r"\[[^\]]*\]", " ", line)
        stripped = re.sub(
            r"^[ \t]*(?:logic|wire|reg|bit|integer|int(?:[ \t]+unsigned)?|localparam|genvar)\b",
            " ",
            stripped,
        )
        for name in _SIGNAL_NAME_RE.findall(stripped):
            if name not in {
                "logic", "wire", "reg", "bit", "integer", "int", "unsigned",
                "localparam", "genvar",
            }:
                names.add(name)
    return names


def _module_regions(text: str) -> tuple[int, int, int] | None:
    """Return (module_start, header_end, text_len) or None."""
    mod = _MODULE_START_RE.search(text)
    if not mod:
        return None
    header_end = text.find(";", mod.end())
    if header_end < 0:
        header_end = mod.end()
    else:
        header_end += 1
    return mod.start(), header_end, len(text)


def _decl_limit(text: str, header_end: int) -> int:
    cut = _BODY_CUT_RE.search(text, header_end)
    inst = re.search(
        r"(?m)^[ \t]*\w+\s+(?:#\s*\(|\w+\s*(?:#\s*\()?\s*\()",
        text[header_end:],
    )
    limit = len(text)
    if cut:
        limit = min(limit, cut.start())
    if inst:
        limit = min(limit, header_end + inst.start())
    return limit


def _last_decl_end(text: str, start: int, limit: int) -> int:
    region = text[start:limit]
    last = 0
    for m in _DECL_LINE_RE.finditer(region):
        semi = region.find(";", m.start())
        if semi >= 0 and start + semi <= limit:
            last = max(last, semi + 1)
        else:
            nl = region.find("\n", m.start())
            last = max(last, nl if nl >= 0 else len(region))
    return start + last if last else start


def _include_is_safe(
    text: str,
    inc: re.Match[str],
    required: tuple[str, ...],
    header_end: int,
    module_start: int,
) -> bool:
    if inc.start() < module_start:
        return False
    region_before = text[header_end:inc.start()]
    region_before = _INCLUDE_LINE_RE.sub("", region_before)
    have = _declared_signals(region_before)
    return all(name in have for name in required)


def _decl_line_for(name: str, decl_types: dict[str, str] | None) -> str:
    if decl_types and name in decl_types:
        typ = decl_types[name].rstrip(";")
        if typ.strip().startswith("logic") or typ.strip().startswith("wire"):
            return f"  {typ};\n" if not typ.endswith(";") else f"  {typ}\n"
        return f"  logic {typ} {name};\n"
    return f"  logic {name};\n"


def normalize_includes(
    text: str,
    *,
    header_dirs: list[Path] | None = None,
    decl_types: dict[str, str] | None = None,
) -> NormalizeResult:
    """Move premature header includes to after the signals those headers use.

    Leaves an already-safe testbench unchanged. Does not invent an include
    (or an I2C template) when the source has no `include.
    """
    original = text or ""
    if not original.strip():
        return NormalizeResult(original, False, "empty")

    dirs = header_dirs if header_dirs is not None else default_header_dirs()
    includes = list(_INCLUDE_LINE_RE.finditer(original))
    if not includes:
        return NormalizeResult(original, False, "no header include to relocate")

    # Preserve first-seen order, drop later duplicates of the same header.
    ordered_names: list[str] = []
    contracts: dict[str, HeaderContract] = {}
    for inc in includes:
        name = inc.group("name")
        if name not in contracts:
            contracts[name] = contract_for_include(name, header_dirs=dirs)
            ordered_names.append(name)

    regions = _module_regions(original)
    if regions is None:
        return NormalizeResult(
            original, False, "no module declaration to anchor the include",
            list(contracts.values()),
        )
    module_start, header_end, _ = regions

    all_required: list[str] = []
    seen_req: set[str] = set()
    for name in ordered_names:
        for ident in contracts[name].required:
            if ident not in seen_req:
                seen_req.add(ident)
                all_required.append(ident)

    already_safe = True
    for inc in includes:
        name = inc.group("name")
        if not _include_is_safe(
            original, inc, contracts[name].required, header_end, module_start
        ):
            already_safe = False
            break
    # Also rewrite if the same header is included more than once.
    if already_safe and len(includes) == len(ordered_names):
        return NormalizeResult(
            original,
            False,
            "include already follows signal declarations",
            list(contracts.values()),
        )

    body = _INCLUDE_LINE_RE.sub("", original)
    body = re.sub(r"\n{3,}", "\n\n", body)
    regions = _module_regions(body)
    if regions is None:
        return NormalizeResult(original, False, "no module declaration to anchor the include")
    _ms, header_end, _ = regions
    # Scan decls past where the include used to sit, up to inst / initial.
    decl_limit = _decl_limit(body, header_end)
    # If required signals are declared later than decl_limit (unusual), do not
    # cut before them — but inst/always is the structural end of the decl area.
    insert_at = _last_decl_end(body, header_end, decl_limit)
    # Prefer inserting after the last *required* signal decl when it is in range.
    if all_required:
        decl_region = body[header_end:decl_limit]
        have_end = 0
        for m in _DECL_LINE_RE.finditer(decl_region):
            names = _declared_signals(m.group(0))
            if names & set(all_required):
                semi = decl_region.find(";", m.start())
                if semi >= 0:
                    have_end = max(have_end, semi + 1)
        if have_end:
            insert_at = max(insert_at, header_end + have_end)

    have = _declared_signals(body[header_end:decl_limit])
    missing = [n for n in all_required if n not in have]
    decl_block = ""
    if missing:
        decl_block = "\n" + "".join(_decl_line_for(n, decl_types) for n in missing)

    include_block = "\n" + "".join(f'  `include "{name}"\n' for name in ordered_names)
    new = body[:insert_at] + decl_block + include_block + body[insert_at:]
    new = re.sub(r"\n{3,}", "\n\n", new)
    if new == original:
        return NormalizeResult(
            original, False, "include already follows signal declarations",
            list(contracts.values()),
        )
    reason = "moved header include(s) to after signal declarations"
    if missing:
        reason += f"; declared missing signals: {', '.join(missing)}"
    if any(len([i for i in includes if i.group('name') == n]) > 1 for n in ordered_names):
        reason += "; collapsed duplicate includes"
    return NormalizeResult(new, True, reason, list(contracts.values()))


def normalize_bfm_include(
    text: str,
    *,
    header_dirs: list[Path] | None = None,
    decl_types: dict[str, str] | None = None,
) -> NormalizeResult:
    """Backward-compatible alias for normalize_includes()."""
    return normalize_includes(text, header_dirs=header_dirs, decl_types=decl_types)
