"""Generate a compilable smoke testbench for the chosen DUT.

Deterministic path: fill the in-repo template from parsed ports (no API).
Optional --llm path may call DashScope when DASHSCOPE_API_KEY is set; on any
failure it falls back to the template. This is a prototype, not a general
testbench generator for arbitrary RTL or UVM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .paths import repo_root, sim_dir
from .run import OpensimError, run_test

_MODULE_RE = re.compile(
    r"module\s+(\w+)\s*(?:#\s*\((.*?)\))?\s*\((.*?)\);",
    re.S,
)
_PORT_RE = re.compile(
    r"(input|output|inout)\s+(?:logic|wire|reg)?\s*(?:\[[^\]]+\])?\s*(\w+)",
)


@dataclass
class DutInfo:
    name: str
    ports: list[tuple[str, str]]  # (dir, name)
    path: Path


def parse_dut(path: Path) -> DutInfo:
    text = Path(path).read_text(encoding="utf-8")
    # Strip line comments to make the port regex safer.
    stripped = re.sub(r"//.*?$", "", text, flags=re.M)
    m = _MODULE_RE.search(stripped)
    if not m:
        raise OpensimError(f"could not parse a module declaration in {path}")
    name = m.group(1)
    port_blob = m.group(3) or ""
    ports = [(d, n) for d, n in _PORT_RE.findall(port_blob)]
    if not ports:
        raise OpensimError(f"no ports parsed from {path}")
    return DutInfo(name=name, ports=ports, path=Path(path))


def _template_path(root: Path | None = None) -> Path:
    return sim_dir(root) / "tb" / "templates" / "tb_smoke.sv.tpl"


def render_template(dut: DutInfo, top: str = "tb_generated_smoke") -> str:
    signals = []
    conns = []
    for direction, name in dut.ports:
        if name == "last_byte_o":
            signals.append("  logic [7:0] last_byte_o;")
        else:
            signals.append(f"  logic {name};")
        conns.append(f"      .{name}({name})")
    sig_block = "\n".join(signals)
    conn_block = ",\n".join(conns)
    tpl = _template_path().read_text(encoding="utf-8")
    return (
        tpl.replace("{{TOP}}", top)
        .replace("{{DUT}}", dut.name)
        .replace("{{SIGNALS}}", sig_block)
        .replace("{{CONNECTIONS}}", conn_block)
        .replace("{{DUT_PATH}}", str(dut.path).replace("\\", "/"))
    )


def generate_testbench(
    dut_path: Path,
    out_sv: Path,
    *,
    use_llm: bool = False,
    root: Path | None = None,
) -> tuple[Path, str]:
    """Write a smoke TB. Returns (path, method) where method is 'template' or 'llm'."""
    root = root or repo_root()
    dut = parse_dut(dut_path)
    method = "template"
    text = render_template(dut)
    if use_llm:
        from .llm import LLMError, api_key_configured, chat

        if not api_key_configured():
            method = "template"  # no key: deterministic path
        else:
            prompt = (
                "Write a self-contained SystemVerilog testbench named tb_generated_smoke "
                "for the following DUT. Use timescale 1ns/1ps, a 10ns clock, include "
                "the helpers via `include \"i2c_lite_bfm.svh\", call $dumpfile(\"trace.vcd\") "
                "and $dumpvars, send I2C START + address 7'h42 + W, expect ACK on sda_oe, "
                "then STOP. Log lines must use the [OPENSIM] prefix and end with "
                "[OPENSIM] PASS test_generated_smoke or [OPENSIM] FAIL test_generated_smoke. "
                "Do not invent ports. Return only SystemVerilog.\n\n"
                f"DUT source:\n{Path(dut_path).read_text(encoding='utf-8')}\n"
            )
            try:
                result = chat(
                    [
                        {
                            "role": "system",
                            "content": "You write compact Verilator-friendly SystemVerilog testbenches.",
                        },
                        {"role": "user", "content": prompt},
                    ]
                )
                raw = result.content
                fence = re.search(r"```(?:systemverilog|verilog|sv)?\s*([\s\S]*?)```", raw)
                candidate = fence.group(1) if fence else raw
                if "module" in candidate and "$display" in candidate:
                    text = candidate
                    method = "llm"
            except LLMError:
                method = "template"
                text = render_template(dut)
    out_sv = Path(out_sv)
    out_sv.parent.mkdir(parents=True, exist_ok=True)
    out_sv.write_text(text, encoding="utf-8")
    return out_sv, method


def generate_and_smoke(
    *,
    dut: Path | None = None,
    out_dir: Path | None = None,
    use_llm: bool = False,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
):
    root = root or repo_root()
    dut = Path(dut) if dut else (root / "sim" / "rtl" / "i2c_lite_target.sv")
    out_dir = Path(out_dir) if out_dir else (sim_dir(root) / "tb" / "generated")
    out_sv = out_dir / "tb_generated_smoke.sv"
    path, method = generate_testbench(dut, out_sv, use_llm=use_llm, root=root)
    result = run_test(
        "test_generated_smoke",
        dut=dut,
        work_dir=work_dir,
        root=root,
        trace=trace,
        tb=path,
        top="tb_generated_smoke",
    )
    return result, method, path
