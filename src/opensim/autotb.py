"""Generate a compilable smoke testbench for a chosen DUT.

The reusable mechanism is: skeleton (declare clocks/resets and DUT ports
before any include that references them; do not invent ports) → normalize
include order from the header's required identifiers → one compile-error
repair retry → template as last resort (never recorded as a model success).

Protocol-specific pieces (I2C stimulus and `i2c_lite_bfm.svh`, byte_reg
stimulus and `byte_reg_bfm.svh`) live in DUT profiles. This is not a general
UVM generator.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import repo_root, sim_dir
from .run import OpensimError, SimResult, run_test
from .tbnormalize import (
    default_header_dirs,
    extract_sv_source,
    looks_like_testbench,
    normalize_includes,
    required_identifiers_for_header,
)

_MODULE_RE = re.compile(
    r"module\s+(\w+)\s*(?:#\s*\((.*?)\))?\s*\((.*?)\);",
    re.S,
)
_PORT_RE = re.compile(
    r"(input|output|inout)\s+(?:logic|wire|reg)?\s*(?:\[([^\]]+)\])?\s*(\w+)",
)

_CLK_CANDIDATES = ("clk", "clk_i", "pclk", "clock", "clk_in")
_RST_CANDIDATES = ("rst_n", "rst_ni", "presetn", "reset_n", "rstn", "resetn", "rst")


@dataclass
class DutInfo:
    name: str
    ports: list[tuple[str, str]]  # (dir, name)
    path: Path
    port_widths: dict[str, str] = field(default_factory=dict)  # name -> "[7:0]" or ""


@dataclass
class AutoTbRun:
    path: Path
    method: str
    text: str
    sim: SimResult | None = None
    compile_error: str | None = None
    model: str | None = None
    requested_model: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    prompt: str = ""
    repair_prompt: str | None = None
    raw_reply: str | None = None
    repair_reply: str | None = None
    extracted: str | None = None
    normalize_reason: str | None = None
    profile: str = ""


def parse_dut(path: Path) -> DutInfo:
    text = Path(path).read_text(encoding="utf-8")
    stripped = re.sub(r"//.*?$", "", text, flags=re.M)
    m = _MODULE_RE.search(stripped)
    if not m:
        raise OpensimError(f"could not parse a module declaration in {path}")
    name = m.group(1)
    port_blob = m.group(3) or ""
    ports: list[tuple[str, str]] = []
    widths: dict[str, str] = {}
    for direction, width, pname in _PORT_RE.findall(port_blob):
        ports.append((direction, pname))
        if width:
            widths[pname] = f"[{width}]"
    if not ports:
        raise OpensimError(f"no ports parsed from {path}")
    return DutInfo(name=name, ports=ports, path=Path(path), port_widths=widths)


def infer_clock_name(dut: DutInfo) -> str | None:
    names = [n for _d, n in dut.ports]
    for cand in _CLK_CANDIDATES:
        if cand in names:
            return cand
    for n in names:
        if "clk" in n.lower() or n.lower() == "clock":
            return n
    return None


def infer_reset_name(dut: DutInfo) -> str | None:
    names = [n for _d, n in dut.ports]
    for cand in _RST_CANDIDATES:
        if cand in names:
            return cand
    for n in names:
        low = n.lower()
        if "rst" in low or "reset" in low:
            return n
    return None


def profile_for(dut: DutInfo) -> str:
    if dut.name == "byte_reg":
        return "byte_reg"
    if dut.name == "i2c_lite_target":
        return "i2c_lite"
    return "generic"


def _logic_decl(name: str, dut: DutInfo) -> str:
    width = dut.port_widths.get(name) or ""
    if width:
        return f"  logic {width} {name};"
    return f"  logic {name};"


def decl_types_from_dut(dut: DutInfo) -> dict[str, str]:
    out: dict[str, str] = {}
    for _d, name in dut.ports:
        width = dut.port_widths.get(name) or ""
        out[name] = f"logic {width} {name}" if width else f"logic {name}"
    return out


def _signal_and_conn_blocks(dut: DutInfo) -> tuple[str, str]:
    signals = [_logic_decl(name, dut) for _d, name in dut.ports]
    conns = [f"      .{name}({name})" for _d, name in dut.ports]
    return "\n".join(signals), ",\n".join(conns)


def _template_path(dut: DutInfo, root: Path | None = None) -> Path | None:
    tb = sim_dir(root) / "tb" / "templates"
    if dut.name == "byte_reg":
        return tb / "tb_byte_reg_smoke.sv.tpl"
    if dut.name == "i2c_lite_target":
        return tb / "tb_smoke.sv.tpl"
    return None


def render_template(dut: DutInfo, top: str = "tb_generated_smoke") -> str:
    """Fill the DUT-specific smoke template (or a generic structural one)."""
    sig_block, conn_block = _signal_and_conn_blocks(dut)
    tpl_path = _template_path(dut)
    if tpl_path is not None and tpl_path.is_file():
        tpl = tpl_path.read_text(encoding="utf-8")
        return (
            tpl.replace("{{TOP}}", top)
            .replace("{{DUT}}", dut.name)
            .replace("{{SIGNALS}}", sig_block)
            .replace("{{CONNECTIONS}}", conn_block)
            .replace("{{DUT_PATH}}", str(dut.path).replace("\\", "/"))
        )
    return _render_generic_template(dut, top=top, sig_block=sig_block, conn_block=conn_block)


def _render_generic_template(
    dut: DutInfo,
    *,
    top: str,
    sig_block: str,
    conn_block: str,
) -> str:
    clk = infer_clock_name(dut) or "clk"
    rst = infer_reset_name(dut)
    clock_block = f"  initial {clk} = 1'b0;\n  always #5 {clk} = ~{clk};\n"
    reset_block = ""
    if rst:
        active_low = rst.lower().endswith("n") or "ni" in rst.lower() or rst.lower().endswith("presetn")
        release = f"    {rst} = 1'b1;" if active_low else f"    {rst} = 1'b0;"
        assert_r = f"    {rst} = 1'b0;" if active_low else f"    {rst} = 1'b1;"
        reset_block = (
            f"{assert_r}\n"
            f"    repeat (2) @ (posedge {clk});\n"
            f"{release}\n"
            f"    repeat (2) @ (posedge {clk});\n"
        )
    return (
        "`timescale 1ns / 1ps\n"
        f"// Generic structural smoke template for {dut.name}. Not a UVM generator.\n"
        f"module {top};\n"
        f"{sig_block}\n\n"
        f"  {dut.name} dut (\n"
        f"{conn_block}\n"
        "  );\n\n"
        f"{clock_block}\n"
        "  initial begin\n"
        '    $dumpfile("trace.vcd");\n'
        f"    $dumpvars(0, {top});\n"
        '    $display("[OPENSIM] test=test_generated_smoke");\n'
        f"{reset_block}"
        '    $display("[OPENSIM] PASS test_generated_smoke");\n'
        "    #20 $finish;\n"
        "  end\n"
        "endmodule\n"
    )


def bfm_contract_text(dut: DutInfo, root: Path | None = None) -> str:
    """Describe the header contract for this DUT's BFM, if any."""
    header_name, tasks = _profile_bfm(dut)
    if not header_name:
        clk = infer_clock_name(dut) or "the clock"
        rst = infer_reset_name(dut) or "the reset"
        return (
            "No protocol BFM is required. Declare every DUT port (including "
            f"{clk} and {rst}) before any `include that references them. "
            "Do not invent ports.\n"
        )
    req = _header_required(header_name, root)
    req_s = ", ".join(req) if req else "(see the header)"
    task_lines = "".join(f"  {line}\n" for line in tasks)
    return (
        f'BFM contract: `include "{header_name}" is a text include, not a '
        "package. It must appear INSIDE module tb_generated_smoke, AFTER "
        f"declarations of {req_s}. It uses those names from the enclosing scope. "
        "Do not put the include before the module, and do not put it before "
        "those declarations.\n"
        "Provided tasks/functions (use these; do not redeclare them):\n"
        f"{task_lines}"
    )


def _profile_bfm(dut: DutInfo) -> tuple[str | None, list[str]]:
    if dut.name == "i2c_lite_target":
        return "i2c_lite_bfm.svh", [
            "task apply_reset;",
            "task i2c_start;",
            "task i2c_stop;",
            "task i2c_write_byte(input logic [7:0] b);",
            "task i2c_sample_ack(output logic acked);  // acked==1 means target ACK (sda_oe)",
            "function automatic [7:0] addr_byte(input logic [6:0] addr, input logic we);",
        ]
    if dut.name == "byte_reg":
        return "byte_reg_bfm.svh", [
            "task apply_reset;",
            "task tick(int n = 1);  // waits n posedge clk_i",
            "task write_byte(input logic [7:0] data);",
        ]
    return None, []


def _header_required(header_name: str, root: Path | None = None) -> tuple[str, ...]:
    from .tbnormalize import find_header

    path = find_header(header_name, default_header_dirs(root))
    if path is None:
        return tuple()
    required, _src = required_identifiers_for_header(path.read_text(encoding="utf-8"))
    return required


def redact_seed_hooks(text: str) -> str:
    """Strip the scripted autofix hook from text shown to the model."""
    out = text
    out = re.sub(
        r"(?m)^[ \t]*//[ \t]*SEED_BUG_INVERT_ADDR[^\n]*\n",
        "",
        out,
    )
    out = re.sub(
        r",?\s*parameter\s+bit\s+SEED_BUG_INVERT_ADDR\s*=\s*1'b0\s*,?",
        "",
        out,
    )
    out = re.sub(
        r"SEED_BUG_INVERT_ADDR\s*\?\s*~ADDR\s*:\s*ADDR",
        "ADDR",
        out,
    )
    out = re.sub(r"SEED_BUG_INVERT_ADDR", "/* omitted */", out)
    return out


def _port_skeleton(dut: DutInfo) -> tuple[str, str, str]:
    """Return (port decls, connections, extra TB signals) for the prompt skeleton."""
    ports, conns = _signal_and_conn_blocks(dut)
    extra = "  logic acked;\n" if dut.name == "i2c_lite_target" else ""
    return ports, conns, extra


def _stimulus_skeleton(dut: DutInfo) -> str:
    if dut.name == "i2c_lite_target":
        return (
            "    apply_reset();\n"
            "    i2c_start();\n"
            "    i2c_write_byte(addr_byte(7'h42, 1'b0));\n"
            "    i2c_sample_ack(acked);\n"
            "    if (!acked) begin\n"
            '      $display("[OPENSIM] FAIL test_generated_smoke");\n'
            "      $finish;\n"
            "    end\n"
            "    i2c_stop();\n"
            '    $display("[OPENSIM] PASS test_generated_smoke");\n'
            "    $finish;\n"
        )
    if dut.name == "byte_reg":
        return (
            "    apply_reset();\n"
            "    write_byte(8'hA5);\n"
            "    tick(2);\n"
            "    if (rdata_o !== 8'hA5) begin\n"
            '      $display("[OPENSIM] FAIL test_generated_smoke");\n'
            "      $finish;\n"
            "    end\n"
            '    $display("[OPENSIM] PASS test_generated_smoke");\n'
            "    $finish;\n"
        )
    clk = infer_clock_name(dut) or "clk"
    rst = infer_reset_name(dut)
    lines = []
    if rst:
        active_low = rst.lower().endswith(("n", "ni")) or "presetn" in rst.lower()
        lines.append(f"    {rst} = 1'b{'0' if active_low else '1'};")
        lines.append(f"    repeat (2) @(posedge {clk});")
        lines.append(f"    {rst} = 1'b{'1' if active_low else '0'};")
        lines.append(f"    repeat (2) @(posedge {clk});")
    lines.append('    $display("[OPENSIM] PASS test_generated_smoke");')
    lines.append("    $finish;")
    return "".join(line + "\n" for line in lines)


def _protocol_instructions(dut: DutInfo) -> str:
    header, _tasks = _profile_bfm(dut)
    clk = infer_clock_name(dut) or "clk"
    rst = infer_reset_name(dut) or "reset"
    include = f'`include "{header}"' if header else "any `include that references those signals"
    common = (
        "Follow the skeleton: declare "
        f"{clk}, {rst}, and every DUT port FIRST, instantiate the DUT, "
        f"generate a 10ns clock, THEN {include}, THEN the stimulus. "
        "Do not invent ports. Do not re-declare BFM tasks. Keep the "
        "testbench under 120 lines. Use timescale 1ns/1ps, $dumpfile(\"trace.vcd\") "
        "and $dumpvars. Log with the [OPENSIM] prefix and finish with "
        "[OPENSIM] PASS test_generated_smoke or [OPENSIM] FAIL test_generated_smoke. "
        "Return only SystemVerilog."
    )
    if dut.name == "i2c_lite_target":
        return (
            "Write a short, self-contained SystemVerilog testbench named "
            "tb_generated_smoke for this I2C-like target. " + common +
            " Send I2C START + address 7'h42 + W, expect ACK on sda_oe, then STOP."
        )
    if dut.name == "byte_reg":
        return (
            "Write a short, self-contained SystemVerilog testbench named "
            "tb_generated_smoke for this 8-bit register. " + common +
            " After reset, write 8'hA5 and check that rdata_o equals 8'hA5."
        )
    return (
        "Write a short, self-contained SystemVerilog testbench named "
        "tb_generated_smoke for this DUT. " + common
    )


def autotb_prompt(dut: DutInfo, root: Path | None = None) -> str:
    """Skeleton prompt. Protocol details come from the DUT profile.

    Does not mention seed hooks. Reusable rules (declaration-then-include,
    no invented ports) are always present; I2C vs byte_reg stimulus is not.
    """
    ports, conns, extra = _port_skeleton(dut)
    header, _tasks = _profile_bfm(dut)
    clk = infer_clock_name(dut) or "clk"
    include_line = f'  `include "{header}"\n' if header else ""
    skeleton = (
        "`timescale 1ns/1ps\n"
        "module tb_generated_smoke;\n"
        f"{ports}\n"
        f"{extra}"
        "\n"
        f"  {dut.name} dut (\n"
        f"{conns}\n"
        "  );\n"
        "\n"
        f"  initial {clk} = 1'b0;\n"
        f"  always #5 {clk} = ~{clk};\n"
        "\n"
        f"{include_line}"
        "\n"
        "  initial begin\n"
        '    $dumpfile("trace.vcd");\n'
        "    $dumpvars(0, tb_generated_smoke);\n"
        f"{_stimulus_skeleton(dut)}"
        "  end\n"
        "endmodule\n"
    )
    cited = Path(dut.path).read_text(encoding="utf-8")
    if dut.name == "i2c_lite_target":
        cited = redact_seed_hooks(cited)
    return (
        f"{_protocol_instructions(dut)}\n\n"
        f"{bfm_contract_text(dut, root)}\n"
        "Skeleton (adapt connections if needed; keep declaration-then-include order):\n"
        f"{skeleton}\n"
        f"DUT source:\n{cited}\n"
    )


def autotb_repair_prompt(previous_tb: str, compile_error: str, dut: DutInfo | None = None) -> str:
    clk = infer_clock_name(dut) if dut else None
    rst = infer_reset_name(dut) if dut else None
    header, _ = _profile_bfm(dut) if dut else (None, [])
    names = ", ".join(n for n in (clk, rst) if n) or "clocks, resets,"
    include = f'`include "{header}"' if header else "a `include"
    return (
        "Your previous testbench failed to compile with Verilator. Return a "
        "corrected, complete SystemVerilog testbench named tb_generated_smoke. "
        f"The usual mistake is placing {include} outside the module or before "
        f"{names} and the DUT port declarations. Declare the signals that any "
        "included header references first, then include the header inside the "
        "module, then the stimulus. Do not invent ports. Keep it short. "
        "Return only SystemVerilog.\n\n"
        "Compile error (cited text; this is not a raw waveform):\n"
        f"{compile_error[:4000]}\n\n"
        "Previous testbench:\n"
        f"{previous_tb}\n"
    )


def _write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def _prepare_model_text(
    raw: str,
    *,
    root: Path | None = None,
    dut_info: DutInfo | None = None,
) -> tuple[str | None, bool, str]:
    """Extract and normalize a model reply. Returns (text, normalized, reason)."""
    extracted = extract_sv_source(raw)
    if not looks_like_testbench(extracted):
        return None, False, "model output was not a usable SystemVerilog testbench"
    norm = normalize_includes(
        extracted,
        header_dirs=default_header_dirs(root),
        decl_types=decl_types_from_dut(dut_info) if dut_info else None,
    )
    return norm.text, norm.changed, norm.reason


def _try_smoke(
    tb_path: Path,
    *,
    dut: Path,
    work_dir: Path | None,
    root: Path,
    trace: bool,
) -> tuple[SimResult | None, str | None]:
    try:
        sim = run_test(
            "test_generated_smoke",
            dut=dut,
            work_dir=work_dir,
            root=root,
            trace=trace,
            tb=tb_path,
            top="tb_generated_smoke",
        )
        return sim, None
    except OpensimError as exc:
        return None, str(exc)


def _chat_tb(prompt: str, *, dut: DutInfo | None = None):
    from .llm import chat

    header, _ = _profile_bfm(dut) if dut else (None, [])
    include = f'`include "{header}"' if header else "any `include"
    return chat(
        [
            {
                "role": "system",
                "content": (
                    "You write compact Verilator-friendly SystemVerilog testbenches. "
                    "Always declare clocks, resets, and DUT ports before "
                    f"{include} that references them. Never include a BFM header "
                    "outside the module. Do not invent ports."
                ),
            },
            {"role": "user", "content": prompt},
        ]
    )


def run_autotb(
    *,
    dut: Path | None = None,
    out_dir: Path | None = None,
    use_llm: bool = False,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
    artifacts: Path | None = None,
    model_reply: str | None = None,
    repair_reply: str | None = None,
    allow_llm_repair: bool = True,
) -> AutoTbRun:
    """Generate, normalize, optionally repair, and smoke-run a testbench.

    `model_reply` / `repair_reply` inject a stored model output so tests do
    not call the API. Methods:

    - template
    - llm  (model TB used as-is)
    - llm-normalized  (include/declaration order fixed)
    - llm-repaired / llm-repaired-normalized
    - llm-unusable-fallback-template
    - llm-error-fallback-template
    - llm-compile-fail-fallback-template

    A template fallback is never reported as llm / llm-normalized / llm-repaired.
    """
    from .llm import LLMError, api_key_configured, redact

    root = root or repo_root()
    dut = Path(dut) if dut else (root / "sim" / "rtl" / "i2c_lite_target.sv")
    out_dir = Path(out_dir) if out_dir else (sim_dir(root) / "tb" / "generated")
    out_sv = out_dir / "tb_generated_smoke.sv"
    info = parse_dut(dut)
    prompt = autotb_prompt(info, root)
    run = AutoTbRun(
        path=out_sv,
        method="template",
        text=render_template(info),
        prompt=prompt,
        profile=profile_for(info),
    )

    want_llm = bool(use_llm or model_reply is not None)
    raw = model_reply
    if want_llm and raw is None:
        if api_key_configured():
            try:
                chat_result = _chat_tb(prompt, dut=info)
                raw = chat_result.content
                run.raw_reply = raw
                run.model = chat_result.model
                run.requested_model = chat_result.requested_model
                run.usage = dict(chat_result.usage or {})
            except (LLMError, TimeoutError, OSError) as exc:
                run.method = "llm-error-fallback-template"
                run.compile_error = redact(str(exc))
                raw = None
        else:
            raw = None
            want_llm = False

    if raw is not None:
        run.raw_reply = raw
        prepared, changed, reason = _prepare_model_text(raw, root=root, dut_info=info)
        run.extracted = extract_sv_source(raw)
        run.normalize_reason = reason
        if prepared is None:
            run.method = "llm-unusable-fallback-template"
            run.compile_error = reason
        else:
            run.text = prepared
            run.method = "llm-normalized" if changed else "llm"

    if artifacts is not None:
        artifacts = Path(artifacts)
        _write(artifacts / "01_autotb_prompt.txt", run.prompt)
        if run.raw_reply is not None:
            _write(artifacts / "01_autotb_response.txt", run.raw_reply)
            _write(
                artifacts / "01_autotb_meta.json",
                json.dumps(
                    {
                        "requested_model": run.requested_model,
                        "model": run.model,
                        "usage": run.usage,
                        "profile": run.profile,
                    },
                    indent=2,
                )
                + "\n",
            )
        elif not want_llm:
            _write(artifacts / "01_autotb_response.txt", "(deterministic template; LLM not invoked)\n")
        if run.compile_error and run.method == "llm-error-fallback-template":
            _write(artifacts / "01_autotb_error.txt", run.compile_error)
        if run.extracted and run.method.startswith("llm") and "fallback" not in run.method:
            _write(artifacts / "autotb" / "tb_generated_smoke.model.sv", run.extracted)

    _write(out_sv, run.text)
    sim, err = _try_smoke(out_sv, dut=dut, work_dir=work_dir, root=root, trace=trace)
    run.sim = sim
    if err:
        run.compile_error = err
        if artifacts is not None:
            _write(Path(artifacts) / "01_autotb_compile_error.txt", err)

        can_repair = (
            allow_llm_repair
            and run.method in {"llm", "llm-normalized"}
            and (repair_reply is not None or (use_llm and api_key_configured() and model_reply is None))
        )
        if can_repair:
            previous = run.text
            rprompt = autotb_repair_prompt(previous, err, info)
            run.repair_prompt = rprompt
            repaired_raw = repair_reply
            if repaired_raw is None:
                try:
                    chat_result = _chat_tb(rprompt, dut=info)
                    repaired_raw = chat_result.content
                    run.model = chat_result.model or run.model
                    run.requested_model = chat_result.requested_model or run.requested_model
                    if chat_result.usage:
                        run.usage = dict(chat_result.usage)
                except (LLMError, TimeoutError, OSError) as exc:
                    repaired_raw = None
                    run.compile_error = (run.compile_error or "") + f"; repair call failed: {redact(str(exc))}"
            if repaired_raw is not None:
                run.repair_reply = repaired_raw
                if artifacts is not None:
                    _write(Path(artifacts) / "01_autotb_repair_prompt.txt", rprompt)
                    _write(Path(artifacts) / "01_autotb_repair_response.txt", repaired_raw)
                prepared, changed, reason = _prepare_model_text(
                    repaired_raw, root=root, dut_info=info
                )
                run.normalize_reason = reason
                if prepared is not None:
                    run.text = prepared
                    run.method = "llm-repaired-normalized" if changed else "llm-repaired"
                    _write(out_sv, run.text)
                    repair_work = Path(work_dir) / "repair" if work_dir else None
                    sim, err2 = _try_smoke(out_sv, dut=dut, work_dir=repair_work, root=root, trace=trace)
                    run.sim = sim
                    if err2:
                        run.compile_error = err2
                    else:
                        err = None
                        if artifacts is not None and sim is not None:
                            _write(Path(artifacts) / "01_autotb_sim.log", sim.log_text)

        if err:
            if run.extracted and artifacts is not None:
                _write(Path(artifacts) / "autotb" / "tb_generated_smoke.model.sv", run.extracted)
            if run.method in {"llm", "llm-normalized", "llm-repaired", "llm-repaired-normalized"}:
                run.method = "llm-compile-fail-fallback-template"
            elif not run.method.endswith("fallback-template"):
                run.method = "llm-compile-fail-fallback-template"
            run.text = render_template(info)
            _write(out_sv, run.text)
            fb_work = Path(work_dir) / "fallback" if work_dir else None
            try:
                run.sim = run_test(
                    "test_generated_smoke",
                    dut=dut,
                    work_dir=fb_work,
                    root=root,
                    trace=trace,
                    tb=out_sv,
                    top="tb_generated_smoke",
                )
            except OpensimError as exc2:
                run.sim = None
                run.compile_error = (
                    (run.compile_error or "") + f"; template fallback also failed: {exc2}"
                )
            if artifacts is not None and run.sim is not None:
                _write(Path(artifacts) / "01_autotb_fallback_sim.log", run.sim.log_text)
    else:
        if artifacts is not None and sim is not None:
            _write(Path(artifacts) / "01_autotb_sim.log", sim.log_text)

    return run


def generate_testbench(
    dut_path: Path,
    out_sv: Path,
    *,
    use_llm: bool = False,
    root: Path | None = None,
    model_reply: str | None = None,
) -> tuple[Path, str]:
    """Write a smoke TB. Returns (path, method). Does not compile.

    For the full normalize/repair/compile pipeline, use run_autotb / generate_and_smoke.
    """
    root = root or repo_root()
    dut = parse_dut(dut_path)
    method = "template"
    text = render_template(dut)
    if model_reply is not None:
        prepared, changed, _reason = _prepare_model_text(model_reply, root=root, dut_info=dut)
        if prepared is not None:
            text = prepared
            method = "llm-normalized" if changed else "llm"
        else:
            method = "llm-unusable-fallback-template"
    elif use_llm:
        from .llm import LLMError, api_key_configured

        if api_key_configured():
            try:
                result = _chat_tb(autotb_prompt(dut, root), dut=dut)
                prepared, changed, _reason = _prepare_model_text(
                    result.content, root=root, dut_info=dut
                )
                if prepared is not None:
                    text = prepared
                    method = "llm-normalized" if changed else "llm"
                else:
                    method = "llm-unusable-fallback-template"
            except (LLMError, TimeoutError, OSError):
                method = "llm-error-fallback-template"
                text = render_template(dut)
    out_sv = Path(out_sv)
    out_sv.parent.mkdir(parents=True, exist_ok=True)
    out_sv.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return out_sv, method


def generate_and_smoke(
    *,
    dut: Path | None = None,
    out_dir: Path | None = None,
    use_llm: bool = False,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
    model_reply: str | None = None,
    repair_reply: str | None = None,
    allow_llm_repair: bool = True,
    artifacts: Path | None = None,
) -> tuple[SimResult | None, str, Path]:
    run = run_autotb(
        dut=dut,
        out_dir=out_dir,
        use_llm=use_llm,
        work_dir=work_dir,
        root=root,
        trace=trace,
        artifacts=artifacts,
        model_reply=model_reply,
        repair_reply=repair_reply,
        allow_llm_repair=allow_llm_repair,
    )
    return run.sim, run.method, run.path
