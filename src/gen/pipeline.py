"""Direction B B1: design-generation pipeline skeleton.

Deterministic only -- this module never calls a model. It validates a
structured spec, checks generated artifacts against a positive
whitelist, scans untrusted artifacts before any tool sees them, runs
the static gate chain (path -> scan -> interface -> lint -> synth ->
tb_compile -> simrun verdict), and registers a passing artifact as a simrun case
with an explicit verdict source (design-gen-design.md section 3).

Verdict independence (H1): the verdict testbench must come from the
registered verdict-TB registry (configs/verdict_tbs.toml, human
edited). A generated TB can never be registered as the verdict TB;
``degraded`` registrations are recorded but never count as a pass.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py<3.11 site fallback
    tomllib = None  # type: ignore[assignment]

SPEC_SCHEMA_VERSION = 1
VERDICT_SOURCES = ("gold_tb", "human_tb", "degraded")
# Line limits (2026-12-20 tiering): RTL stays a hard cap against
# runaway generation; TB/SVA are soft warnings only -- B3e showed
# 21/24 first-gate failures were TB/SVA line overruns, punishing
# thorough testbenches. Real constraints are token/review cost,
# accounted elsewhere, not line count.
LINE_LIMITS = {"rtl": 400}
SOFT_LINE_LIMITS = {"tb": 600, "assert": 200}

# Coding rules baked into generation prompts (deterministic
# failures prevented at the source, not repaired by model rounds).
CODING_RULES = (
    "explicit widths on every literal and expression; no implicit "
    "width extension or truncation",
    "always_ff for sequential logic with non-blocking assigns; "
    "always_comb for combinational logic with blocking assigns",
    "every file ends with exactly one newline; no tabs; no "
    "trailing whitespace",
    "ports exactly as the spec interface table: same names, "
    "directions and widths; no extra ports",
    "no lint waiver comments (lint_off/lint_save/pragma); "
    "waivers are harness-held only",
    "no force/release/bind/defparam/DPI/hierarchical references",
    # TB subset (2026-12-22 compile_error decomposition): 5/6
    # compile_error TBs were legal SV rejected by the verdict
    # compiler; the subset was never declared. TB compiles with
    # the RTL alone under Icarus Verilog 12 (-g2012), same
    # command as kill measurement.
    "generated TB must compile with Icarus Verilog 12 (-g2012) "
    "together with the RTL alone: no concurrent assertions "
    "(assert/assume/cover property) in the TB, use immediate "
    "assertions; no return/break inside tasks, use a status "
    "flag; no struct or nested queue types, use plain "
    "arrays with head/tail pointers for the reference model; "
    "no array default-pattern initialization ('{default: ...}), "
    "initialize in an initial block or loop",
    "TB must not instantiate the SVA checker module; SVA is a "
    "standalone artifact and is not part of the TB compile "
    "file set",
    "no SystemVerilog reserved words (e.g. expect) as "
    "task/function/variable identifiers",
    # Checker rules R1-R5 (formal evidence design section 8,
    # 2026-12-25 spike samples): deterministic failures prevented
    # at generation, detected by checker_rule_hits in scan.
    "checker R1: $rose/$fell on a registered output is sampled "
    "one cycle after the event; a consequent referencing a "
    "same-cycle combinational input must align with $past(input) "
    "or use the |=> form",
    "checker R2: hold assertions must update the tracking model "
    "in the completion cycle or exempt the done cycle; a hold "
    "model that lags one cycle false-fires on the next completion",
    "checker R3: an assertion whose consequent constrains DUT "
    "inputs is an environment property: annotate // env_property "
    "and put it in the environment model, never as a DUT "
    "obligation assertion",
    "checker R4: no $isunknown in the checker; it is "
    "constant-false under 2-state formal semantics and the "
    "assertion vacuously passes -- assert a defined value after "
    "reset instead",
    "checker R5: immediate assertions in the tracking model go "
    "in a single-clock always @(posedge clk) block with a "
    "guarding condition, not in an async always_ff block",
    "checker subset: single clock @(posedge clk), disable iff, "
    "|-> / |=> / plain consequent, $past/$rose/$fell/$stable; "
    "## delay chains, sequence operators and multi-clock "
    "properties are unsupported by formal translation and are "
    "reported per assertion, never silently dropped",
    "no assume in checker source; assumptions come only from "
    "the declared, audited assumption list",
    "checker spec mapping: annotate each concurrent assertion "
    "with // spec_ref: <clause> (semantics.<key>, constraint.<n> "
    "or behavior.p<n>) on or above its label line; unannotated "
    "assertions count as unmapped coverage gaps",
)

# SystemVerilog reserved words; shared with evalset (which imports
# this table) so the scan blacklist and the spec leakage check
# cannot drift apart.
SV_KEYWORDS = frozenset("""
always always_comb always_ff assign begin bit break byte case casex
casez clocking const continue default disable do else end endcase
endfunction endgenerate endmodule endpackage endprogram endproperty
endsequence endtask enum event expect export extends extern final for
foreach forever fork forkjoin function generate genvar if import
initial inout input inside int integer interface join join_any
join_none local localparam logic longint modport module new null
output package parameter posedge negedge priority program property
protected pure rand randc ref reg return sequence shortint signed
static string struct super tagged task this time timeunit timeprecision
type typedef union unique until untyped use var virtual void wait
while wire with within
""".split())

# TB construct blacklist (scan layer): constructs legal in modern
# SV but rejected by Icarus 12, the kill-measurement compiler.
# Hits are deterministic evidence with the replacement pattern,
# routed to tb_repair -- never a terminal verdict on the model.
# (construct, pattern, alternative)
_TB_CONSTRUCT_BLACKLIST = (
    ("concurrent_assertion",
     re.compile(r"\b(?:assert|assume|cover)\s+property\b"),
     "use immediate assertions (assert (...) else $error) in the TB"),
    ("break",
     re.compile(r"\bbreak\s*;"),
     "replace break with a status/done flag checked by the loop"),
    ("struct_type",
     re.compile(r"\bstruct\b"),
     "replace struct with plain packed vectors or parallel arrays"),
    # Plain queues of packed vectors compile under Icarus 12
    # (sync_fifo_af milestone TB killed 6/6 with ref_mem [$]);
    # only nested queues / struct queues are rejected, and the
    # struct half is caught by struct_type above.
    ("nested_queue",
     re.compile(r"\[\s*\$\s*(?::[^\]]*)?\]\s*\[\s*\$"),
     "replace nested queues with fixed-size arrays + head/tail "
     "pointers"),
    ("array_default_init",
     re.compile(r"'\{\s*default\s*:"),
     "initialize arrays in an initial block or for loop"),
    ("sva_instantiation",
     re.compile(r"\b(\w+_sva)\s+\w+\s*\("),
     "TB must not instantiate the SVA checker; SVA is a "
     "standalone artifact outside the TB compile file set"),
)


def generation_rules(spec: Spec) -> str:
    """Deterministic coding-rules block for generation prompts."""
    ports = "\n".join(
        f"- {p['name']}: {p['dir']} width={p['width']}"
        for p in spec.interface)
    rules = "\n".join(f"- {r}" for r in CODING_RULES)
    return (f"Module {spec.module} interface (sole truth):\n{ports}\n"
            f"Coding rules (hard):\n{rules}\n")
SEMANTIC_KEYS = ("reset", "latency", "handshake", "overflow",
                 "undefined_inputs")
_SPEC_FIELDS = {"schema_version", "spec_id", "module", "interface",
                "parameters", "clocking", "behavior", "constraints",
                "semantics"}
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_SPEC_ID_RE = re.compile(r"^[a-z][a-z0-9_]*_v[0-9]+$")

# Denylists (H4/H5). Scan runs before any tool preprocessing.
_COMMON_DENY = [
    (re.compile(r"SIMRUN"), "verdict marker string"),
    (re.compile(r"\bimport\s+\"DPI"), "DPI-C import"),
    (re.compile(r"\$(system|fopen|fclose|fwrite|fdisplay|readmem[hb]|"
                r"writemem[hb]|value\$plusargs|test\$plusargs)\b"),
     "file/system task"),
    (re.compile(r"`include\s+\"([^\"]+)\""), "include"),  # checked below
]
_RTL_DENY = [
    (re.compile(r"\$(finish|fatal|stop)\b"), "simulation control in RTL"),
    (re.compile(r"\b(force|release|bind|defparam)\b"),
     "force/bind/defparam in RTL"),
    (re.compile(r"\b\w+\.\w+\s*(?:<=|=)"), "hierarchical assignment"),
]
# H5: waiver detection is comment-aware and separate from the
# code-only denylist; exact pre-registered patterns only.
_WAIVER_RE = re.compile(
    r"verilator\s+lint_(off|save)|pragma\s+coverage\s+off", re.I)
_TB_DENY = [
    (re.compile(r"\b(force|release|bind|defparam)\b"),
     "force/bind/defparam in generated TB"),
]


class GenError(ValueError):
    """Spec/registration contract violation (caller error, exit 2)."""


@dataclass
class Spec:
    spec_id: str
    module: str
    interface: list[dict[str, Any]]
    parameters: dict[str, Any]
    clocking: dict[str, Any]
    behavior: str
    constraints: list[str]
    semantics: dict[str, str]
    path: Path | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "spec_id": self.spec_id, "module": self.module,
            "interface": self.interface, "parameters": self.parameters,
            "clocking": self.clocking, "constraints": self.constraints,
            "semantics": self.semantics,
            "behavior_chars": len(self.behavior),
        }


def _scalar(text: str) -> Any:
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        out: dict[str, Any] = {}
        inner = text[1:-1].strip()
        if inner:
            for part in re.split(r",\s*(?=[A-Za-z_][\w]*\s*:)", inner):
                key, _, value = part.partition(":")
                out[key.strip()] = _scalar(value)
        return out
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if text in ("true", "false"):
        return text == "true"
    return text.strip("'\"")


def parse_spec_text(text: str, *, path: Path | None = None) -> Spec:
    """Parse Markdown + machine head; reject unknown/missing fields."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise GenError("spec: missing '---' machine head")
    try:
        end = next(i for i in range(1, len(lines))
                   if lines[i].strip() == "---")
    except StopIteration:
        raise GenError("spec: unterminated machine head") from None
    head, body = lines[1:end], "\n".join(lines[end + 1:]).strip()
    raw: dict[str, Any] = {}
    i = 0
    while i < len(head):
        line = head[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if line[0] in " \t":
            raise GenError(f"spec: unexpected indent: {line!r}")
        key, sep, value = line.partition(":")
        if not sep:
            raise GenError(f"spec: bad head line: {line!r}")
        key, value = key.strip(), value.strip()
        if key in raw:
            raise GenError(f"spec: duplicate field {key}")
        if value == "|":  # block scalar
            block = []
            i += 1
            while i < len(head) and (head[i].startswith("  ")
                                     or not head[i].strip()):
                block.append(head[i][2:] if head[i].startswith("  ")
                             else "")
                i += 1
            raw[key] = "\n".join(block).strip()
            continue
        if value == "":  # nested list or map
            items: list[Any] = []
            mapping: dict[str, Any] = {}
            i += 1
            while i < len(head) and head[i].startswith("  "):
                item = head[i].strip()
                if item.startswith("- "):
                    items.append(_scalar(item[2:]))
                else:
                    k, _, v = item.partition(":")
                    mapping[k.strip()] = _scalar(v)
                i += 1
            raw[key] = items if items else mapping
            continue
        raw[key] = _scalar(value)
        i += 1
    unknown = set(raw) - _SPEC_FIELDS
    if unknown:
        raise GenError(f"spec: unknown field(s) {sorted(unknown)} "
                       f"(schema v{SPEC_SCHEMA_VERSION})")
    if int(raw.get("schema_version", SPEC_SCHEMA_VERSION)) \
            != SPEC_SCHEMA_VERSION:
        raise GenError("spec: unsupported schema_version "
                       f"{raw.get('schema_version')!r}")
    for required in ("spec_id", "module", "interface", "clocking",
                     "semantics"):
        if required not in raw:
            raise GenError(f"spec: missing required field {required}")
    spec_id, module = str(raw["spec_id"]), str(raw["module"])
    if not _SPEC_ID_RE.match(spec_id):
        raise GenError(f"spec: spec_id {spec_id!r} must be "
                       "<name>_v<version>")
    if not _ID_RE.match(module):
        raise GenError(f"spec: bad module name {module!r}")
    interface = raw["interface"]
    if not isinstance(interface, list) or not interface:
        raise GenError("spec: interface must be a non-empty port list")
    seen: set[str] = set()
    for port in interface:
        if not isinstance(port, dict) or set(port) - {
                "name", "dir", "width", "clock_domain"}:
            raise GenError(f"spec: bad interface entry {port!r}")
        name = str(port.get("name", ""))
        if not _ID_RE.match(name) or name in seen:
            raise GenError(f"spec: bad/duplicate port {name!r}")
        seen.add(name)
        if port.get("dir") not in ("in", "out", "inout"):
            raise GenError(f"spec: port {name} dir must be in/out/inout")
        width = port.get("width", 1)
        if not (isinstance(width, int) and width > 0) and not (
                isinstance(width, str) and width):
            raise GenError(f"spec: port {name} bad width {width!r}")
        port.setdefault("width", 1)
    clocking = raw["clocking"]
    if not isinstance(clocking, dict) or not clocking.get("clk") \
            or not clocking.get("reset"):
        raise GenError("spec: clocking needs clk and reset semantics")
    semantics = raw["semantics"]
    if not isinstance(semantics, dict):
        raise GenError("spec: semantics must be a map")
    missing = [k for k in SEMANTIC_KEYS
               if not str(semantics.get(k, "")).strip()]
    if missing:
        raise GenError("spec: semantics missing explicit declaration "
                       f"for {missing} (H7 checklist)")
    behavior = str(raw.get("behavior", "")).strip() or body
    if not behavior:
        raise GenError("spec: behavior text is empty")
    constraints = raw.get("constraints") or []
    if not isinstance(constraints, list) or not all(
            isinstance(c, str) for c in constraints):
        raise GenError("spec: constraints must be a list of strings")
    parameters = raw.get("parameters") or {}
    if not isinstance(parameters, dict):
        raise GenError("spec: parameters must be a map")
    return Spec(spec_id=spec_id, module=module, interface=interface,
                parameters=parameters, clocking=clocking,
                behavior=behavior, constraints=constraints,
                semantics={k: str(v) for k, v in semantics.items()},
                path=path)


def spec_path(root: Path, spec_id: str) -> Path:
    if not _SPEC_ID_RE.match(spec_id or ""):
        raise GenError(f"bad spec_id {spec_id!r}")
    return root / "specs" / f"{spec_id}.md"


def load_spec(root: Path, spec_id: str) -> Spec:
    path = spec_path(root, spec_id)
    if not path.is_file():
        raise GenError(f"unregistered spec_id {spec_id!r} "
                       f"(expected specs/{spec_id}.md)")
    spec = parse_spec_text(path.read_text(encoding="utf-8"), path=path)
    if spec.spec_id != spec_id:
        raise GenError(f"spec file declares {spec.spec_id!r}, "
                       f"registered as {spec_id!r}")
    return spec


def artifact_paths(root: Path, spec: Spec) -> dict[str, Path]:
    base = root / "gen" / spec.spec_id
    return {
        "rtl": base / "rtl" / f"{spec.module}.sv",
        "tb": base / "tb" / f"{spec.module}_tb.sv",
        "assert": base / "assert" / f"{spec.module}_sva.sv",
    }


@dataclass
class Stage:
    name: str
    status: str  # pass | fail | error | skipped
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def _stage_record(stages: list[Stage]) -> list[dict[str, Any]]:
    return [{"stage": s.name, "status": s.status, "detail": s.detail,
             **({"data": s.data} if s.data else {})} for s in stages]


def _check_whitelist(root: Path, spec: Spec) -> Stage:
    paths = artifact_paths(root, spec)
    base = (root / "gen" / spec.spec_id)
    problems: list[str] = []
    if not paths["rtl"].is_file():
        problems.append(f"missing RTL artifact {paths['rtl'].name}")
    if base.is_dir():
        allowed = {p.resolve() for p in paths.values()}
        for found in sorted(base.rglob("*")):
            if found.is_symlink():
                problems.append(f"symlink not allowed: {found.name}")
            elif found.is_file() and found.resolve() not in allowed:
                problems.append(
                    f"non-whitelisted artifact: "
                    f"{found.relative_to(base)}")
    warnings: list[str] = []
    for kind, path in paths.items():
        if path.is_file():
            count = len(path.read_text(encoding="utf-8",
                                       errors="replace").splitlines())
            if kind in LINE_LIMITS and count > LINE_LIMITS[kind]:
                problems.append(
                    f"{kind} {count} lines exceeds hard limit "
                    f"{LINE_LIMITS[kind]} (E2)")
            elif kind in SOFT_LINE_LIMITS and \
                    count > SOFT_LINE_LIMITS[kind]:
                warnings.append(
                    f"{kind} {count} lines over soft limit "
                    f"{SOFT_LINE_LIMITS[kind]} (recorded, not gated)")
    if problems:
        return Stage("whitelist", "fail", "; ".join(problems),
                     {"soft_warnings": warnings})
    return Stage("whitelist", "pass",
                 "artifacts within positive whitelist and line limits",
                 {"soft_warnings": warnings} if warnings else {})


def _strip_comments_and_strings(text: str) -> tuple[str, str]:
    """Return (code-only, comments-stripped) views of SystemVerilog.

    Denylist patterns must match constructs, not prose: B2 showed
    comments like "no bind" / "after reset release" and $error
    strings like "did not force outputs" tripping the scan. The
    code-only view blanks comments and string contents; the second
    view blanks only comments so `include paths stay checkable.
    Blanking preserves length and newlines. Unterminated comment or
    string blanks to end of text (fail-closed for scanning).
    """
    code: list[str] = []
    no_comments: list[str] = []
    i, n = 0, len(text)
    while i < n:
        pair = text[i:i + 2]
        if pair == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank = " " * (j - i)
            code.append(blank)
            no_comments.append(blank)
            i = j
        elif pair == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank = "".join(c if c == "\n" else " " for c in text[i:j])
            code.append(blank)
            no_comments.append(blank)
            i = j
        elif text[i] == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] in '"\n':
                    break
                j += 1
            j = min(j + 1, n) if j < n and text[j] == '"' else j
            code.append("".join(c if c == "\n" else " "
                                for c in text[i:j]))
            no_comments.append(text[i:j])
            i = j
        else:
            code.append(text[i])
            no_comments.append(text[i])
            i += 1
    return "".join(code), "".join(no_comments)


def normalize_artifacts(root: Path, spec: Spec) -> Stage:
    """Deterministic format pre-repair (orchestration layer).

    Fixes EOF newline, trailing whitespace and leading tabs before
    the gate chain. Diff is archived under data/gen/; this stage
    never counts as a repair round and never calls a model.
    """
    records = []
    for kind, path in artifact_paths(root, spec).items():
        if not path.is_file():
            continue
        before = path.read_text(encoding="utf-8", errors="replace")
        lines = []
        for line in before.splitlines():
            stripped = line.rstrip()
            lead = len(stripped) - len(stripped.lstrip("\t "))
            head = stripped[:lead].expandtabs(2)
            lines.append(head + stripped[lead:])
        after = "\n".join(lines).rstrip("\n") + "\n" if lines else ""
        if after != before:
            path.write_text(after, encoding="utf-8")
            diff = "".join(difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"{kind}/before", tofile=f"{kind}/after"))
            records.append({"kind": kind, "file": path.name,
                            "diff": diff[:4000]})
    if records:
        out_dir = root / "data" / "gen"
        out_dir.mkdir(parents=True, exist_ok=True)
        archive = out_dir / f"{spec.spec_id}.normalize.json"
        archive.write_text(json.dumps(
            {"spec_id": spec.spec_id, "counts_repair_round": False,
             "changes": records}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return Stage("normalize", "pass",
                 f"{len(records)} artifact(s) format-normalized",
                 {"counts_repair_round": False,
                  "changed": [r["kind"] for r in records]})


def _tb_construct_hits(code_only: str, filename: str) -> list[dict]:
    """Blacklist hits in generated TB (code-only view, line-aware).

    return/break are only flagged inside task bodies: return with
    a value is ordinary function code, and flagging it would
    repeat the B2 scan false-positive lesson. break is flagged
    anywhere in the TB (Icarus 12 rejects it in loops too).
    """
    hits: list[dict] = []

    def add(construct: str, pos: int, alternative: str) -> None:
        hits.append({"construct": construct, "file": filename,
                     "line": code_only.count("\n", 0, pos) + 1,
                     "alternative": alternative})

    for construct, pattern, alternative in _TB_CONSTRUCT_BLACKLIST:
        for match in pattern.finditer(code_only):
            add(construct, match.start(), alternative)
    for task in re.finditer(r"\btask\b.*?\bendtask\b",
                            code_only, flags=re.S):
        for match in re.finditer(r"\breturn\b[^;]*;",
                                 task.group(0)):
            add("task_return", task.start() + match.start(),
                "replace return inside tasks with a status flag "
                "and structured if/else")
    # Reserved word as task/function name: the name is the last
    # identifier before '(' or ';' (return types like
    # "function automatic logic [7:0] foo" must not flag "logic").
    for match in re.finditer(
            r"\b(?:task|function)\b([^;(]*)[;(]", code_only):
        idents = re.findall(r"[A-Za-z_]\w*", match.group(1))
        if idents and idents[-1] in SV_KEYWORDS:
            add("reserved_identifier", match.start(),
                f"{idents[-1]!r} is a SystemVerilog reserved "
                "word; rename the task/function")
    return sorted(hits, key=lambda h: (h["line"], h["construct"]))


def _scan_problems_for(kind: str, path: Path) -> tuple[list[str], str]:
    """Denied-construct problems for one artifact + its code-only
    text. Shared by the scan stage and formal-observe eligibility:
    formal tools only ever see RTL+SVA, so only those two artifacts
    must be scan-clean before sby/Verilator touch them."""
    problems: list[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    if _WAIVER_RE.search(text):
        problems.append(f"{path.name}: waiver lint_off/lint_save "
                        "attempt (lint:waiver_attempt)")
    code_only, no_comments = _strip_comments_and_strings(text)
    deny = _COMMON_DENY + (_RTL_DENY if kind == "rtl" else _TB_DENY)
    for pattern, label in deny:
        # Patterns whose construct lives inside a string literal
        # (include path, DPI import, verdict marker) must scan the
        # comments-stripped view; code_only blanks strings and made
        # the DPI/marker checks dead (found by F0 eligibility test).
        haystack = (no_comments if label in (
            "include", "DPI-C import", "verdict marker string")
            else code_only)
        for match in pattern.finditer(haystack):
            if label == "include":
                inc = match.group(1)
                if "/" in inc or "\\" in inc or ".." in inc:
                    problems.append(
                        f"{path.name}: include escapes artifact "
                        f"dir: {inc!r}")
                continue
            problems.append(f"{path.name}: {label}")
            break
    return problems, code_only


def _scan_artifacts(root: Path, spec: Spec) -> Stage:
    problems: list[str] = []
    tb_hits: list[dict] = []
    checker_hits: list[dict] = []
    paths = artifact_paths(root, spec)
    for kind, path in paths.items():
        if not path.is_file():
            continue
        found, code_only = _scan_problems_for(kind, path)
        problems.extend(found)
        if kind == "tb":
            tb_hits.extend(_tb_construct_hits(code_only, path.name))
        if kind == "assert":
            # F1: R1-R5 hits are scan evidence (non-failing, so
            # existing verdicts do not change); an undeclared
            # assume is the one hard intercept (design 4.3 --
            # assume is the formal cheating surface).
            from .formal import checker_rule_hits
            rtl_text = (paths["rtl"].read_text(
                encoding="utf-8", errors="replace")
                if paths["rtl"].is_file() else None)
            checker_hits = checker_rule_hits(
                path.read_text(encoding="utf-8", errors="replace"),
                rtl_text)
            for hit in checker_hits:
                if hit["rule"] == "assume":
                    problems.append(
                        f"{path.name}:{hit['line']}: undeclared "
                        "assume in checker source "
                        "(formal:assume_not_declared); assumptions "
                        "come only from the declared list")
    for hit in tb_hits:
        problems.append(
            f"{hit['file']}:{hit['line']}: TB construct "
            f"{hit['construct']} not in Icarus 12 subset "
            f"(tb_compile:{hit['construct']}); "
            f"{hit['alternative']}")
    if problems:
        data: dict[str, Any] = {}
        if tb_hits:
            data["evidence"] = {"type": "tb_construct_blacklist",
                                "hits": tb_hits[:20]}
        if checker_hits:
            data["checker_rule_hits"] = checker_hits[:20]
        return Stage("scan", "fail", "; ".join(sorted(set(problems))),
                     data)
    return Stage("scan", "pass", "no denied constructs",
                 {"checker_rule_hits": checker_hits[:20]}
                 if checker_hits else {})


def _run_tool(cmd: list[str], *, cwd: Path, timeout_s: float,
              env: dict[str, str]) -> tuple[int | None, str]:
    """Isolated tool run: own temp cwd, timeout, capped output, no net
    env passthrough beyond PATH/HOME."""
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout_s,
                              capture_output=True, text=True)
        out = (proc.stdout + proc.stderr)[-8000:]
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        return None, f"timeout after {timeout_s}s"
    except OSError as exc:
        return None, f"tool unavailable: {exc}"


def _tool_env() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home()),
            "LC_ALL": "C"}


def _elaboration_evidence(out: str, rtl: Path) -> dict[str, Any]:
    """Structured interface-elaboration evidence (file:line:message).

    The crc_packet_parser smoke case: Yosys rejected int'(MAX_PAYLOAD)
    with a syntax error, the stage recorded only a truncated detail
    string (with a local absolute path) and no diff, so the repair
    round had nothing deterministic to act on and repeated the same
    signature. Evidence must name the construct, not just fail.
    """
    m = re.search(r"([^\s:]+\.(?:sv|v)):(\d+):\s*ERROR:\s*(.+)", out)
    return {"type": "interface_elaboration",
            "file": Path(m.group(1)).name if m else rtl.name,
            "line": int(m.group(2)) if m else None,
            "message": (m.group(3).strip()[:300] if m
                        else out.strip()[-300:]),
            "tool": "yosys read_verilog -sv"}


def _strip_int_casts(text: str) -> tuple[str, list[str]]:
    """Remove int'(...) / integer'(...) casts Yosys -sv rejects.

    Deterministic and semantics-preserving for the observed shape
    (loop bound / comparison operand): the cast only widens to a
    signed 32-bit integer, dropping it keeps the operand value.
    Balanced-paren scan so nested expressions survive.
    """
    actions: list[str] = []
    out: list[str] = []
    i = 0
    pat = re.compile(r"\b(?:int|integer)'\s*\(")
    while True:
        m = pat.search(text, i)
        if not m:
            out.append(text[i:])
            break
        depth = 0
        j = m.end() - 1
        while j < len(text):
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= len(text):
            out.append(text[i:])
            break
        out.append(text[i:m.start()])
        out.append("(" + text[m.end():j] + ")")
        actions.append(f"removed int cast at char {m.start()}")
        i = j + 1
    return "".join(out), actions


def deterministic_interface_repair(
        text: str, evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Evidence-driven deterministic interface repair (no model).

    Only repairs whose correctness is checkable by re-elaboration
    against the spec interface table are applied:
    - interface_elaboration syntax errors: strip int'(...) casts
      the elaborator rejects;
    - interface_diff with exactly one missing and one extra port
      of identical direction/width: rename the extra port (whole
      word, so internal uses stay consistent).
    Direction/width mismatches and ambiguous diffs are semantic:
    no action, they stay model-repair territory. The caller must
    re-elaborate and only keep the repair if ports then match the
    spec table; a repair that does not verify is discarded.
    Never counts as a repair round.
    """
    actions: list[str] = []
    repaired = text
    etype = evidence.get("type")
    if etype == "interface_elaboration":
        repaired, actions = _strip_int_casts(repaired)
    elif etype == "interface_diff":
        diff = evidence.get("diff") or []
        missing = [d for d in diff if d.get("kind") == "missing_port"]
        extra = [d for d in diff if d.get("kind") == "extra_port"]
        if len(missing) == 1 and len(extra) == 1:
            want, got = missing[0], extra[0]
            exp, act = want.get("expected") or {}, got.get("actual") or {}
            if (exp.get("dir") == act.get("dir")
                    and exp.get("width") == act.get("width")):
                repaired, n = re.subn(
                    rf"\b{re.escape(str(got['port']))}\b",
                    str(want["port"]), repaired)
                if n:
                    actions.append(
                        f"renamed port {got['port']} -> {want['port']} "
                        f"({n} occurrences)")
    return {"text": repaired, "actions": actions,
            "changed": repaired != text,
            "counts_repair_round": False}


def _elaborate_ports(rtl: Path, spec: Spec,
                     timeout_s: float) -> tuple[dict | None, str]:
    """Yosys elaboration -> actual port table, or (None, output)."""
    with tempfile.TemporaryDirectory(prefix="gen-iface-") as tmp:
        script = (f"read_verilog -sv {rtl}; "
                  f"hierarchy -check -top {spec.module}; proc; "
                  f"write_json {tmp}/ports.json")
        code, out = _run_tool(["yosys", "-q", "-p", script],
                              cwd=Path(tmp), timeout_s=timeout_s,
                              env=_tool_env())
        if code != 0:
            return None, out
        data = json.loads(Path(tmp, "ports.json").read_text())
    module = (data.get("modules") or {}).get(spec.module)
    if module is None:
        return None, f"module {spec.module} not found after elaboration"
    return ({name: (p.get("direction"), len(p.get("bits") or []))
             for name, p in (module.get("ports") or {}).items()}, "")


def _port_diff(spec: Spec, actual: dict) -> tuple[list[str], list[dict]]:
    problems: list[str] = []
    diff: list[dict[str, Any]] = []
    for port in spec.interface:
        name = port["name"]
        want_dir = {"in": "input", "out": "output",
                    "inout": "inout"}[port["dir"]]
        if name not in actual:
            problems.append(f"missing port {name}")
            diff.append({"kind": "missing_port", "port": name,
                         "expected": {"dir": want_dir,
                                      "width": port["width"]},
                         "actual": None})
            continue
        direction, width = actual[name]
        if direction != want_dir:
            problems.append(f"port {name} dir {direction} != {want_dir}")
            diff.append({"kind": "direction", "port": name,
                         "expected": want_dir, "actual": direction})
        if isinstance(port["width"], int) and width != port["width"]:
            problems.append(
                f"port {name} width {width} != {port['width']}")
            diff.append({"kind": "width", "port": name,
                         "expected": port["width"], "actual": width})
    extra = set(actual) - {p["name"] for p in spec.interface}
    if extra:
        problems.append(f"extra ports {sorted(extra)}")
        diff.extend({"kind": "extra_port", "port": n,
                     "expected": None,
                     "actual": {"dir": actual[n][0],
                                "width": actual[n][1]}}
                    for n in sorted(extra))
    return problems, diff


def _pyslang_fallback_evidence(rtl: Path,
                               spec: Spec) -> dict[str, Any]:
    """pyslang fallback interface evidence (record-only).

    Spike 2026-12-21: pyslang port extraction agreed with Yosys
    34/34 and succeeded on the crc int'(...) cases Yosys rejects.
    But slang's accept set differs from the verdict compiler, so
    this never gates, never passes/fails a stage, and never
    triggers or blocks deterministic repair -- it only enriches
    the evidence pack when Yosys elaboration fails, so the repair
    round sees the actual port table and diff. pyslang is an
    optional dependency: unavailable or erroring degrades to an
    ``available: False`` record, never an exception (CI has no
    pyslang and must not fail on its absence).
    """
    base: dict[str, Any] = {"type": "pyslang_fallback",
                            "tool": "pyslang",
                            "record_only": True}
    try:
        from pyslang import ast, syntax
    except Exception as exc:  # ImportError or broken install
        return {**base, "available": False,
                "reason": f"pyslang unavailable: {type(exc).__name__}"}
    try:
        text = rtl.read_text(encoding="utf-8", errors="replace")
        tree = syntax.SyntaxTree.fromText(text)
        comp = ast.Compilation()
        comp.addSyntaxTree(tree)
        instances = list(comp.getRoot().topInstances)
        inst = next((m for m in instances if m.name == spec.module),
                    instances[0] if instances else None)
        if inst is None:
            return {**base, "available": True, "ports": {},
                    "diff": [], "problems": ["no top instance found"]}
        dirs = {"In": "input", "Out": "output", "InOut": "inout",
                "Ref": "ref"}
        actual: dict[str, tuple] = {}
        ports: dict[str, dict[str, Any]] = {}
        for port in inst.body.portList:
            direction = dirs.get(
                str(port.direction).rsplit(".", 1)[-1],
                str(port.direction).lower())
            width = int(getattr(port.type, "bitWidth", 0) or 0)
            # Unpacked-dimension ports report bitWidth 0; record
            # width as None plus the type string instead of a
            # misleading 0-width diff.
            actual[port.name] = (direction, width or None)
            ports[port.name] = {
                "dir": direction, "width": width or None,
                "signed": bool(getattr(port.type, "isSigned", False)),
                "type": str(port.type)}
        problems, diff = _port_diff(spec, actual)
        return {**base, "available": True, "module": inst.name,
                "ports": dict(sorted(ports.items())),
                "diff": diff, "problems": problems}
    except Exception as exc:
        return {**base, "available": False,
                "reason": f"pyslang extraction failed: "
                          f"{type(exc).__name__}: {exc}"[:300]}


def _try_deterministic_repair(root: Path, spec: Spec, rtl: Path,
                              evidence: dict[str, Any],
                              timeout_s: float) -> Stage | None:
    """Apply + verify a deterministic repair; write back only on pass.

    Verification is the formal interface path itself: re-elaborate
    the repaired text and require an exact spec-table match. Diff
    is archived under data/gen/ like normalize; never a repair
    round, never a model call.
    """
    before = rtl.read_text(encoding="utf-8", errors="replace")
    fix = deterministic_interface_repair(before, evidence)
    if not fix["changed"]:
        return None
    with tempfile.TemporaryDirectory(prefix="gen-iface-fix-") as tmp:
        candidate = Path(tmp) / rtl.name
        candidate.write_text(fix["text"], encoding="utf-8")
        actual, _out = _elaborate_ports(candidate, spec, timeout_s)
    if actual is None:
        return None
    problems, _diff = _port_diff(spec, actual)
    if problems:
        return None
    rtl.write_text(fix["text"], encoding="utf-8")
    diff_text = "".join(difflib.unified_diff(
        before.splitlines(keepends=True),
        fix["text"].splitlines(keepends=True),
        fromfile="rtl/before", tofile="rtl/after"))
    out_dir = root / "data" / "gen"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{spec.spec_id}.interface-repair.json").write_text(
        json.dumps({"spec_id": spec.spec_id,
                    "counts_repair_round": False,
                    "evidence": evidence, "actions": fix["actions"],
                    "diff": diff_text[:4000]},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return Stage("interface", "pass",
                 "ports match spec interface table after "
                 "deterministic repair: " + "; ".join(fix["actions"]),
                 {"ports": {k: {"dir": v[0], "width": v[1]}
                            for k, v in sorted(actual.items())},
                  "deterministic_repair": {
                      "actions": fix["actions"],
                      "counts_repair_round": False,
                      "evidence": evidence}})


def _interface_stage(root: Path, spec: Spec, timeout_s: float) -> Stage:
    """Elaborate with Yosys and compare port JSON to the spec table.

    Elaboration syntax errors and unambiguous port diffs first go
    through deterministic repair (verified by re-elaboration);
    only unverifiable/semantic mismatches fail to model repair,
    carrying structured evidence either way.
    """
    rtl = artifact_paths(root, spec)["rtl"]
    if shutil.which("yosys") is None:
        return Stage("interface", "error", "yosys not available",
                     {"pyslang_fallback":
                      _pyslang_fallback_evidence(rtl, spec)})
    actual, out = _elaborate_ports(rtl, spec, timeout_s)
    if actual is None:
        evidence = _elaboration_evidence(out, rtl)
        # Record-only enrichment; deterministic repair triggering
        # keys off evidence["type"] and is unchanged.
        evidence["pyslang_fallback"] = _pyslang_fallback_evidence(
            rtl, spec)
        fixed = _try_deterministic_repair(root, spec, rtl, evidence,
                                          timeout_s)
        if fixed is not None:
            return fixed
        return Stage("interface", "fail",
                     f"elaboration failed: {evidence['file']}:"
                     f"{evidence['line']}: {evidence['message']}",
                     {"evidence": evidence})
    problems, diff = _port_diff(spec, actual)
    if problems:
        evidence = {"type": "interface_diff", "diff": diff}
        fixed = _try_deterministic_repair(root, spec, rtl, evidence,
                                          timeout_s)
        if fixed is not None:
            return fixed
        return Stage("interface", "fail", "; ".join(problems),
                     {"evidence": evidence})
    return Stage("interface", "pass", "ports match spec interface table",
                 {"ports": {k: {"dir": v[0], "width": v[1]}
                            for k, v in sorted(actual.items())}})


def _lint_stage(root: Path, spec: Spec, timeout_s: float) -> Stage:
    rtl = artifact_paths(root, spec)["rtl"]
    if shutil.which("verilator") is None:
        return Stage("lint", "error", "verilator not available")
    with tempfile.TemporaryDirectory(prefix="gen-lint-") as tmp:
        code, out = _run_tool(
            ["verilator", "--lint-only", "-Wall", "--top-module",
             spec.module, str(rtl)],
            cwd=Path(tmp), timeout_s=timeout_s, env=_tool_env())
    warnings = [ln for ln in out.splitlines() if "%Warning" in ln]
    diagnostics = []
    for ln in out.splitlines():
        m = re.match(r"%(Warning|Error)(?:-([A-Z0-9_]+))?: "
                     r"([^:\s]+):(\d+)(?::(\d+))?: (.*)", ln)
        if m:
            diagnostics.append({
                "severity": m.group(1).lower(),
                "rule": m.group(2) or m.group(1).upper(),
                "file": Path(m.group(3)).name,
                "line": int(m.group(4)),
                "message": m.group(6)[:200]})
    evidence = {"evidence": {"type": "lint_diagnostics",
                             "diagnostics": diagnostics[:20]},
                "warnings": warnings[:20]}
    if code is None:
        return Stage("lint", "error", out)
    if code != 0:
        return Stage("lint", "fail", out[-800:], evidence)
    return Stage("lint", "pass", f"{len(warnings)} warning(s) recorded",
                 evidence)


def _tb_compile_evidence(out: str, tb: Path,
                         hits: list[dict]) -> dict[str, Any]:
    """First-error evidence for a generated-TB compile failure.

    The repair round must see the compiler's first error verbatim
    (file:line:message, basename only -- no local absolute paths)
    plus the construct class, or it blind-rewrites the TB and
    the compile_error reproduces (milestone 12x1: 4/4 unchanged
    after two tb_repair rounds).
    """
    m = re.search(r"([^\s:]+\.(?:sv|v)):(\d+):\s*(?:error:\s*)?(.+)",
                  out)
    construct = hits[0]["construct"] if hits else "syntax"
    if not hits and "Unknown module" in out:
        construct = "unknown_module"
    evidence = {"type": "tb_compile", "construct": construct,
            "file": Path(m.group(1)).name if m else tb.name,
            "line": int(m.group(2)) if m else None,
            "message": (m.group(3).strip()[:300] if m
                        else out.strip()[-300:]),
            "first_error": out.strip().splitlines()[0][:300]
            if out.strip() else "",
            "blacklist_hits": hits[:20],
            "tool": "iverilog -g2012 (RTL + generated TB)"}
    # A bare "syntax error" with no blacklist hit gives the
    # repair round no localization (crc B arm, 2026-12-23 A/B:
    # first error unchanged after a full round). Attach the
    # source lines around the error, bounded, basename only.
    if construct == "syntax" and not hits and m:
        try:
            lines = tb.read_text(encoding="utf-8",
                                 errors="replace").splitlines()
        except OSError:
            lines = []
        ln = int(m.group(2))
        lo, hi = max(1, ln - 2), min(len(lines), ln + 2)
        if lines and lo <= hi:
            evidence["source_context"] = "\n".join(
                f"{tb.name}:{i}: {lines[i - 1][:160]}"
                for i in range(lo, hi + 1))[:800]
    return evidence


def _tb_compile_stage(root: Path, spec: Spec,
                      timeout_s: float) -> Stage:
    """Compile generated RTL + generated TB (kill-measurement cmd).

    The generated TB's first compile used to happen inside kill
    measurement, after the gate, with no feedback channel: sim
    verdict uses the gold TB, lint checks RTL only. This stage
    runs the identical iverilog command as kill measurement
    (RTL + TB, no SVA file) inside the gate so compile_error
    surfaces in round 0 with first-error evidence. A tool abort
    (signal exit / rc 134) is tool_crash, never a TB verdict.
    """
    paths = artifact_paths(root, spec)
    tb = paths["tb"]
    if not tb.is_file():
        # Missing TB is a fail, not "not applicable" (2026-12-23
        # static_pass routing fix): skipped terminated the gate
        # chain before sim, _gate_record fell back to
        # static_pass and classification returned None, so the
        # repair prompt forbade writing the TB it needed.
        expected = (f"gen/{spec.spec_id}/tb/"
                    f"{spec.module}_tb.sv")
        present = [f"gen/{spec.spec_id}/{kind}/"
                   f"{path.name}"
                   for kind, path in paths.items()
                   if path.is_file()]
        return Stage("tb_compile", "fail",
                     f"tb_missing: expected {expected}",
                     {"evidence": {
                         "type": "tb_missing",
                         "expected": expected,
                         "present": present,
                         "tool": "artifact presence check"}})
    if shutil.which("iverilog") is None:
        return Stage("tb_compile", "error", "iverilog not available")
    text = tb.read_text(encoding="utf-8", errors="replace")
    code_only, _ = _strip_comments_and_strings(text)
    hits = _tb_construct_hits(code_only, tb.name)
    with tempfile.TemporaryDirectory(prefix="gen-tb-compile-") as tmp:
        code, out = _run_tool(
            ["iverilog", "-g2012", "-o", str(Path(tmp) / "sim.vvp"),
             str(paths["rtl"]), str(tb)],
            cwd=Path(tmp), timeout_s=timeout_s, env=_tool_env())
    if code is None:
        return Stage("tb_compile", "error", out)
    if code < 0 or code == 134:
        # iverilog internal assertion abort (packet_fifo queue
        # construct): a tool defect, labelled separately so it
        # is never counted against the model or the TB.
        return Stage("tb_compile", "error",
                     f"tool_crash: iverilog aborted (rc={code})",
                     {"evidence": {"type": "tool_crash",
                                   "tool": "iverilog -g2012",
                                   "returncode": code,
                                   "blacklist_hits": hits[:20],
                                   "output_tail": out.strip()[-300:]}})
    if code != 0:
        evidence = _tb_compile_evidence(out, tb, hits)
        return Stage("tb_compile", "fail",
                     f"tb_compile:{evidence['construct']}: "
                     f"{evidence['file']}:{evidence['line']}: "
                     f"{evidence['message']}",
                     {"evidence": evidence})
    return Stage("tb_compile", "pass",
                 "generated TB compiles with RTL under "
                 "iverilog -g2012 (kill-measurement command)")


def _synth_stage(root: Path, spec: Spec, timeout_s: float) -> Stage:
    rtl = artifact_paths(root, spec)["rtl"]
    if shutil.which("yosys") is None:
        return Stage("synth", "error", "yosys not available")
    with tempfile.TemporaryDirectory(prefix="gen-synth-") as tmp:
        script = (f"read_verilog -sv {rtl}; "
                  f"synth -top {spec.module}; stat")
        code, out = _run_tool(["yosys", "-p", script], cwd=Path(tmp),
                              timeout_s=timeout_s, env=_tool_env())
    if code is None:
        return Stage("synth", "error", out)
    if code != 0:
        return Stage("synth", "fail", out[-800:])
    if "no_latches" in spec.constraints and re.search(
            r"\$dlatch|inferred latch", out, re.IGNORECASE):
        return Stage("synth", "fail",
                     "latch inferred but spec constraint no_latches")
    cells = re.search(r"Number of cells:\s+([0-9]+)", out)
    return Stage("synth", "pass", "synthesizable (Yosys generic)",
                 {"cells": int(cells.group(1)) if cells else None})


def load_verdict_registry(root: Path) -> dict[str, dict[str, Any]]:
    path = root / "configs" / "verdict_tbs.toml"
    if not path.is_file():
        return {}
    if tomllib is None:
        raise GenError("verdict registry needs Python 3.11+ tomllib")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return dict(data.get("verdict_tbs") or {})


def _validate_verdict(root: Path, spec: Spec, verdict_source: str,
                      verdict_tb_id: str) -> dict[str, Any]:
    if verdict_source not in VERDICT_SOURCES:
        raise GenError(f"verdict_source must be one of "
                       f"{VERDICT_SOURCES}, got {verdict_source!r}")
    if not verdict_tb_id:
        raise GenError("verdict_tb_id is required (H1)")
    generated = {f"{spec.module}_tb", spec.spec_id,
                 f"gen/{spec.spec_id}"}
    if verdict_tb_id in generated or verdict_tb_id.startswith("gen/"):
        raise GenError(
            "generated TB cannot be registered as verdict TB (H1); "
            "verdict must come from configs/verdict_tbs.toml")
    entry = load_verdict_registry(root).get(verdict_tb_id)
    if entry is None:
        raise GenError(f"unregistered verdict_tb_id {verdict_tb_id!r} "
                       "(register it in configs/verdict_tbs.toml)")
    for required in ("source", "top", "test"):
        if not entry.get(required):
            raise GenError(f"verdict_tb {verdict_tb_id} missing "
                           f"{required}")
    if entry.get("source_kind") == "generated":
        raise GenError("verdict_tb source_kind=generated is refused (H1)")
    return entry


def _write_registry(root: Path, spec: Spec, verdict_tb_id: str,
                    entry: dict[str, Any]) -> Path:
    """Deterministic dynamic registration + audit record (H2 extension)."""
    rtl_rel = f"gen/{spec.spec_id}/rtl/{spec.module}.sv"
    out_dir = root / "data" / "gen"
    out_dir.mkdir(parents=True, exist_ok=True)
    registry = out_dir / f"{spec.spec_id}.regress.toml"
    tool = entry.get("tool", "icarus")
    registry.write_text(
        "# Generated by gen_register (deterministic); do not hand-edit.\n"
        f"[cases.{spec.spec_id}]\n"
        f"description = \"generated {spec.module} from {spec.spec_id}\"\n"
        f"sources = [\"{rtl_rel}\", \"{entry['source']}\"]\n\n"
        f"[cases.{spec.spec_id}.tests.verdict]\n"
        f"tool = \"{tool}\"\n"
        f"top = \"{entry['top']}\"\n"
        f"test = \"{entry['test']}\"\n"
        "timeout_cap_s = 120\n"
        "log_policy = \"raw\"\n", encoding="utf-8")
    return registry


# Formal evidence F0 observe (formal-evidence-integration-design.md):
# the formal stage records a graded distribution only. It is
# explicitly non-blocking -- its stage status is "observe", never
# pass/fail/error, so _gate_record and classify_gate cannot let it
# change status / counts_as_pass / signature / classification.
NON_BLOCKING_STAGES = frozenset({"formal"})


_FORMAL_CLASS_TO_FAILURE = {
    "rtl_suspect": "formal:rtl_suspect",
    "checker_suspect": "formal:checker_suspect",
    "env_assumption_missing": "formal:env_assumption",
    "unknown": "formal:unknown",
}


def _formal_stage(root: Path, spec: Spec, *,
                  per_assertion_timeout_s: float,
                  budget_s: float, mode: str = "observe",
                  gold_rtl_path: Path | None = None,
                  ) -> tuple[Stage, dict[str, Any]]:
    from .formal import run_formal
    paths = artifact_paths(root, spec)
    block = run_formal(
        spec_id=spec.spec_id, rtl_path=paths["rtl"],
        sva_path=paths["assert"], spec_path=spec.path,
        work_dir=root / "data" / "gen" / "formal" / spec.spec_id,
        mode=mode,
        per_assertion_timeout_s=per_assertion_timeout_s,
        budget_s=budget_s, trace_ref_base=root,
        gold_rtl_path=gold_rtl_path)
    dist = block["distribution"]
    detail = (f"formal {mode} ({block['status']}): "
              + ", ".join(f"{g}={dist[g]}" for g in dist if dist[g])
              + "; evidence only, not a verdict")
    data: dict[str, Any] = {"distribution": dist,
                            "formal_status": block["status"]}
    if mode == "evidence":
        # F1 routing surface: classify_gate expands these into
        # per-assertion diagnostics. Stage status stays
        # non-blocking ("evidence", never fail/error), so gate
        # status/counts_as_pass/signature do not change; only
        # classification route gains the formal diagnostics.
        data["formal_diagnostics"] = [
            {"failure_class": _FORMAL_CLASS_TO_FAILURE.get(
                a.get("classification"), "formal:unknown"),
             "assertion_id": a.get("id"),
             "classification": a.get("classification"),
             "classification_basis": a.get("classification_basis"),
             "trace_ref": a.get("trace_ref"),
             "replay": a.get("replay"),
             "evidence_summary": a.get("evidence_summary")}
            for a in block.get("assertions") or []
            if a.get("grade") == "counterexample"]
    return Stage("formal", mode, detail, data), block


def _formal_eligible(root: Path, spec: Spec) -> str | None:
    """None if formal tools may see RTL+SVA, else the reason not.

    Formal depends on RTL+SVA only, not the TB -- and the archived
    sentinel cases where it matters most (packet/crc) stop at scan
    on TB constructs, before synth. Observe therefore also runs at
    early gate failures, but only when RTL and SVA themselves are
    present and scan-clean: a denied construct there (DPI, bind,
    include escape, waiver) must never reach sby/Verilator."""
    paths = artifact_paths(root, spec)
    for kind in ("rtl", "assert"):
        if not paths[kind].is_file():
            return f"missing {kind} artifact {paths[kind].name}"
        problems, _ = _scan_problems_for(kind, paths[kind])
        if problems:
            return (f"{kind} artifact not scan-clean: "
                    + "; ".join(sorted(set(problems))))
    return None


def gen_gate(root: Path, spec_id: str, *, verdict_source: str | None = None,
             verdict_tb_id: str | None = None,
             timeout_s: float = 60.0,
             formal: str = "off",
             formal_per_assertion_timeout_s: float = 180.0,
             formal_budget_s: float = 600.0,
             formal_gold_rtl_path: Path | None = None,
             ) -> dict[str, Any]:
    """Run the B1 gate chain; sim verdict only with a verdict source.

    formal="observe" (F0) inserts the non-blocking formal evidence
    stage after synth, before tb_compile (formal depends on
    RTL+SVA only, not the TB), and adds the graded formal block to
    the record. At an earlier gate failure it still runs -- that is
    where the evidence matters -- provided RTL+SVA are present and
    scan-clean (_formal_eligible). Default "off" keeps the B0
    baseline record shape except formal=None. formal="evidence"
    (F1) additionally classifies reproduced counterexamples and
    routes them via classification; gate status/counts_as_pass
    still do not change. formal_gold_rtl_path is eval-only
    (gold same-trigger classification), never exposed via MCP.
    """
    if formal not in ("off", "observe", "evidence"):
        raise GenError(f"formal must be 'off', 'observe' or "
                       f"'evidence', got {formal!r}")
    spec = load_spec(root, spec_id)
    formal_block: dict[str, Any] | None = None
    if formal in ("observe", "evidence"):
        formal_block = {"schema_version": 1, "mode": formal,
                        "status": "not_run",
                        "reason": "gate chain stopped at whitelist"}
    stages: list[Stage] = [normalize_artifacts(root, spec)]

    def run_formal_once() -> None:
        nonlocal formal_block
        if formal not in ("observe", "evidence") or any(
                s.name == "formal" for s in stages):
            return
        reason = _formal_eligible(root, spec)
        if reason is not None:
            formal_block = {"schema_version": 1, "mode": formal,
                            "status": "not_run", "reason": reason}
            return
        stage, formal_block = _formal_stage(
            root, spec,
            per_assertion_timeout_s=formal_per_assertion_timeout_s,
            budget_s=formal_budget_s, mode=formal,
            gold_rtl_path=formal_gold_rtl_path)
        stages.append(stage)  # non-blocking: never short-circuits

    stage = _check_whitelist(root, spec)
    stages.append(stage)
    if stage.status != "pass":
        return _gate_record(spec, stages, formal_block)
    stage = _scan_artifacts(root, spec)
    stages.append(stage)
    if stage.status != "pass":
        run_formal_once()
        return _gate_record(spec, stages, formal_block)
    for fn in (_interface_stage, _lint_stage, _synth_stage):
        stage = fn(root, spec, timeout_s)
        stages.append(stage)
        if stage.status != "pass":
            run_formal_once()
            return _gate_record(spec, stages, formal_block)
    run_formal_once()
    stage = _tb_compile_stage(root, spec, timeout_s)
    stages.append(stage)
    if stage.status != "pass":
        return _gate_record(spec, stages, formal_block)
    if verdict_source is None and verdict_tb_id is None:
        stages.append(Stage("sim", "skipped",
                            "no verdict_source supplied; static gate "
                            "only, not a pass verdict"))
        return _gate_record(spec, stages, formal_block)
    entry = _validate_verdict(root, spec, verdict_source or "",
                              verdict_tb_id or "")
    registry = _write_registry(root, spec, verdict_tb_id or "", entry)
    from simrun import SimRequest, load_and_run
    result = load_and_run(
        SimRequest(case_id=spec.spec_id, test_id="verdict"),
        root=root, registry_path=registry,
        work_root=root / "data" / "simrun")
    status = "pass" if result.status == "pass" else (
        "error" if result.status in ("error", "tool_missing") else "fail")
    stages.append(Stage("sim", status,
                        f"simrun verdict {result.status} via "
                        f"{verdict_source}/{verdict_tb_id}",
                        {"sim": result.to_record(),
                         "verdict_source": verdict_source,
                         "verdict_tb_id": verdict_tb_id,
                         "counts_as_pass": bool(
                             result.status == "pass"
                             and verdict_source != "degraded")}))
    return _gate_record(spec, stages, formal_block)


def _gate_record(spec: Spec, stages: list[Stage],
                 formal_block: dict[str, Any] | None = None
                 ) -> dict[str, Any]:
    failed = next((s for s in stages if s.status == "fail"), None)
    errored = next((s for s in stages if s.status == "error"), None)
    sim = next((s for s in stages if s.name == "sim"), None)
    if failed:
        status = "fail"
    elif errored:
        status = "error"
    elif sim and sim.status == "pass":
        status = "pass"
    else:
        status = "static_pass"
    signature = None
    if failed or errored:
        bad = failed or errored
        signature = (f"sigv1:gen_gate:{bad.status}:{spec.spec_id}:"
                     f"{bad.name}")
    record = {"spec_id": spec.spec_id, "module": spec.module,
            "status": status, "stages": _stage_record(stages),
            "signature": signature,
            # F0: graded formal evidence block, or None when off.
            # Never an input to status/counts_as_pass/classification.
            "formal": formal_block,
            "counts_as_pass": bool(status == "pass" and sim
                                   and sim.data.get("counts_as_pass"))}
    from .loop import classify_gate
    record["classification"] = classify_gate(record)
    return record


def gen_register(root: Path, spec_id: str, *, verdict_source: str,
                 verdict_tb_id: str) -> dict[str, Any]:
    """Register gate-passing artifacts; audit record under data/gen/."""
    spec = load_spec(root, spec_id)
    entry = _validate_verdict(root, spec, verdict_source, verdict_tb_id)
    gate = gen_gate(root, spec_id, verdict_source=verdict_source,
                    verdict_tb_id=verdict_tb_id)
    if gate["status"] not in ("pass",):
        raise GenError(
            f"gen_register refused: gate status {gate['status']} "
            f"(signature {gate['signature']}); fix artifacts first")
    registry = _write_registry(root, spec, verdict_tb_id, entry)
    audit = {
        "spec_id": spec_id, "module": spec.module,
        "verdict_source": verdict_source, "verdict_tb_id": verdict_tb_id,
        "registry": str(registry.relative_to(root)),
        "case_id": spec_id, "test_id": "verdict",
        "counts_as_pass": gate["counts_as_pass"],
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "gate_status": gate["status"],
    }
    audit_path = root / "data" / "gen" / f"{spec_id}.registration.json"
    audit_path.write_text(json.dumps(audit, ensure_ascii=False,
                                     indent=2), encoding="utf-8")
    audit["audit"] = str(audit_path.relative_to(root))
    return audit
