"""B3d eval-set tests: freeze, leakage, denominator, self-check.

Acceptance fixtures per design-gen-b3-design.md B3d + M11: each
contract violation is constructed and must be rejected deterministically.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.gen.eval_layers import (Checkpoint, Metering, StopPolicy,
                                 layer_config, smoke_plan)
from src.gen.evalset import (EvalSetError, leakage_check, load_evalset,
                             selfcheck, validate_evalset,
                             verdict_contract_check)
from src.gen.replay import discover_artifacts

SPEC = """---
schema_version: 1
spec_id: {qid}
module: {module}
interface:
  - {{name: clk, dir: in, width: 1}}
  - {{name: rst_n, dir: in, width: 1}}
  - {{name: en_i, dir: in, width: 1}}
  - {{name: count_o, dir: out, width: 4}}
parameters: {{WIDTH: 4}}
clocking: {{clk: rising, reset: async_active_low}}
constraints:
  - no_latches
semantics:
  reset: async active-low, count_o is 0 while rst_n is low
  latency: count_o changes only on a rising edge or reset
  handshake: none, en_i is a level sampled each rising edge
  overflow: counting wraps modulo 16
  undefined_inputs: X/Z inputs are not specified
behavior: |
  A 4-bit up counter. While en_i is high at rising edges count_o
  increments by one, wrapping from 15 to 0. {extra}
---
"""

GOLD = """module {module} (input logic clk, input logic rst_n,
  input logic en_i, output logic [3:0] count_o);
  logic [3:0] secret_state_q;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) secret_state_q <= 4'd0;
    else if (en_i) secret_state_q <= secret_state_q + 4'd1;
  end
  assign count_o = secret_state_q;
endmodule
"""

TB = """module tb_{module};
  logic clk = 0, rst_n = 0, en_i = 0;
  logic [3:0] count_o;
  int simrun_checks = 0, simrun_errors = 0;
  {module} dut (.clk(clk), .rst_n(rst_n), .en_i(en_i),
                .count_o(count_o));
  always #5 clk = ~clk;
  initial begin
    #12 rst_n = 1;
    simrun_checks++; if (count_o !== 4'd0) simrun_errors++;
    en_i = 1;
    repeat (3) @(posedge clk);
    #1 simrun_checks++; if (count_o !== 4'd3) simrun_errors++;
    $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
    $finish;
  end
  initial begin #10000 $display("checks=%0d errors=%0d", simrun_checks, 99);
    $finish; end
endmodule
"""

TRACE = """# traceability

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| T1 | reset | `reset check` |
| T2 | latency | `latency check` |
| T3 | handshake | `handshake check` |
| T4 | overflow | `overflow check` |
| T5 | undefined_inputs | `undefined check` |

未覆盖：X/Z 输入。
"""


def build_set(root: Path, *, spec_extra: str = "",
              mutant_class: str = "killable",
              reclassification: str = "",
              gold_tb_errors: int = 3) -> None:
    entries = []
    for layer in ("l1", "l2", "l3"):
        for i in range(4):
            qid = f"{layer}_counter{i}_v1"
            module = f"{layer}_counter{i}"
            qdir = root / "eval" / "b3" / "questions" / qid
            (qdir / "gold").mkdir(parents=True)
            (qdir / "mutants").mkdir(parents=True)
            (qdir / "spec.md").write_text(
                SPEC.format(qid=qid, module=module, extra=spec_extra))
            (qdir / "gold" / f"{module}.sv").write_text(
                GOLD.format(module=module))
            (qdir / "gold" / f"tb_{module}.sv").write_text(
                TB.format(module=module))
            (qdir / "traceability.md").write_text(TRACE)
            mutants = []
            for j in range(1, 7):
                mname = f"m{j}_step{j}.sv"
                body = GOLD.format(module=module).replace(
                    "+ 4'd1", f"+ 4'd{j + 1}")
                (qdir / "mutants" / mname).write_text(body)
                mutants.append(
                    f'  {{id = "m{j}_step{j}", '
                    f'path = "eval/b3/questions/{qid}/mutants/{mname}", '
                    f'change = "step {j + 1}", '
                    f'classification = "{mutant_class}", '
                    f'gold_tb_errors = {gold_tb_errors}'
                    + (f', reclassification = "{reclassification}"'
                       if reclassification else "") + "}")
            entries.append(
                f'[[questions]]\nid = "{qid}"\nlayer = "{layer}"\n'
                f'module = "{module}"\n'
                f'spec = "eval/b3/questions/{qid}/spec.md"\n'
                f'gold_rtl = "eval/b3/questions/{qid}/gold/{module}.sv"\n'
                f'gold_tb = "eval/b3/questions/{qid}/gold/tb_{module}.sv"\n'
                f'traceability = "eval/b3/questions/{qid}/traceability.md"\n'
                f'mutants = [\n' + ",\n".join(mutants) + "\n]\n")
    manifest = root / "eval" / "b3" / "manifest.toml"
    manifest.write_text("version = 1\n\n" + "\n".join(entries))


class EvalSetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_frozen_set_loads_and_validates(self):
        build_set(self.root)
        es = load_evalset(self.root)
        self.assertEqual(len(es.questions), 12)
        self.assertTrue(all(q.denominator == 6 for q in es.questions))
        self.assertEqual(validate_evalset(es), [])

    def test_freeze_digest_changes_on_edit(self):
        build_set(self.root)
        es = load_evalset(self.root)
        before = es.freeze_digest()
        spec = self.root / es.questions[0].spec
        spec.write_text(spec.read_text() + "\n")
        self.assertNotEqual(before, es.freeze_digest())

    def test_leak_gold_internal_identifier(self):
        build_set(self.root, spec_extra="The secret_state_q holds it.")
        es = load_evalset(self.root)
        problems = leakage_check(self.root, es.questions[0])
        self.assertTrue(any("secret_state_q" in p for p in problems))

    def test_leak_mutant_word(self):
        build_set(self.root, spec_extra="No mutant shall pass.")
        es = load_evalset(self.root)
        problems = leakage_check(self.root, es.questions[0])
        self.assertTrue(any("leak word" in p for p in problems))

    def test_reclassification_without_record_rejected(self):
        build_set(self.root, mutant_class="equivalent")
        with self.assertRaises(EvalSetError):
            load_evalset(self.root)

    def test_reclassification_with_record_shrinks_denominator(self):
        build_set(self.root, mutant_class="equivalent",
                  reclassification="reviewed 2026-12-19: behavior equal")
        es = load_evalset(self.root)
        self.assertTrue(all(q.denominator == 0 for q in es.questions))

    def test_killable_with_zero_gold_errors_rejected(self):
        build_set(self.root, gold_tb_errors=0)
        with self.assertRaises(EvalSetError):
            load_evalset(self.root)

    def test_bare_counter_names_rejected_by_verdict_contract(self):
        # B3e L2/L3 regression: bare checks/errors passes a direct
        # run but compile-errors under the simrun wrapper, so the
        # frozen set must reject it at validate time.
        build_set(self.root)
        es = load_evalset(self.root)
        q = es.questions[0]
        tb = self.root / q.gold_tb
        tb.write_text(tb.read_text()
                      .replace("simrun_checks", "checks")
                      .replace("simrun_errors", "errors"))
        problems = verdict_contract_check(self.root, q)
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("simrun_checks" in p for p in problems))
        self.assertTrue(validate_evalset(es))

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog missing")
    def test_selfcheck_gold_pass_mutants_killed(self):
        build_set(self.root)
        es = load_evalset(self.root)
        records = selfcheck(es)
        self.assertEqual(len(records), 12)
        for rec in records.values():
            self.assertEqual(rec["gold_errors"], 0)
            self.assertTrue(all(e > 0
                                for e in rec["mutant_errors"].values()))


class RealEvalSetTest(unittest.TestCase):
    """The frozen in-repo set must validate (B3d acceptance)."""

    def test_repo_set_validates(self):
        root = Path(__file__).resolve().parents[1]
        if not (root / "eval" / "b3" / "manifest.toml").is_file():
            self.skipTest("eval/b3 not in this checkout")
        es = load_evalset(root)
        self.assertEqual(validate_evalset(es), [])



class EvalPyramidTest(unittest.TestCase):
    """L0/smoke layer wiring: presets, stop policy, metering, checkpoint."""

    def test_smoke_preset(self):
        cfg = layer_config("smoke")
        self.assertEqual(cfg.runs_per_question, 1)
        self.assertEqual(cfg.max_repair_rounds, 3)
        self.assertEqual(cfg.same_signature_stop, 2)
        self.assertEqual(cfg.workers, 4)
        self.assertFalse(cfg.report_success_rate)
        plan = smoke_plan(["spi_master_v1", "packet_fifo_v1",
                           "crc_packet_parser_v1", "i2c_target_v1",
                           "other_v1"])
        self.assertEqual(len(plan["jobs"]), 4)
        with self.assertRaises(ValueError):
            smoke_plan(["spi_master_v1"])

    def test_stop_policy_same_signature_two(self):
        policy = StopPolicy(layer_config("smoke"))
        self.assertIsNone(policy.observe("sig-a", "sim:behavior"))
        policy.begin_repair()
        self.assertEqual(policy.observe("sig-a", "sim:behavior"),
                         "same_signature")
        det = StopPolicy(layer_config("smoke"))
        det.observe("sig-b", "lint:width")
        det.begin_repair()
        self.assertEqual(det.observe("sig-b", "lint:width"),
                         "deterministic_same_signature")

    def test_metering_true_sum_and_context_trio(self):
        m = Metering(evidence_tokens_est=100)
        m.add_transcript(
            '{"type":"status","phase":"step_end","usage":'
            '{"inputTokens":10,"outputTokens":5,"cacheReadTokens":90,'
            '"cacheWriteTokens":1}}\n'
            '{"type":"status","phase":"step_end","usage":'
            '{"inputTokens":20,"outputTokens":5,"cacheReadTokens":80}}\n'
            '{"type":"compaction","note":"compacted"}\n')
        rec = m.record()
        self.assertEqual(rec["steps"], 2)
        self.assertEqual(rec["non_cache_tokens"], 41)
        self.assertEqual(rec["cache_read_tokens"], 170)
        self.assertEqual(rec["peak_context_tokens"], 100)
        self.assertEqual(rec["compaction_events"], 1)
        self.assertEqual(rec["evidence_share"], 1.0)

    def test_checkpoint_skip_completed(self):
        with tempfile.TemporaryDirectory() as td:
            ck = Checkpoint(Path(td), "smoke")
            plan = [{"spec_id": "a_v1", "run": 1},
                    {"spec_id": "b_v1", "run": 1}]
            self.assertEqual(len(ck.pending(plan)), 2)
            ck.save({"spec_id": "a_v1", "run": 1, "verdict": "pass"})
            self.assertEqual(ck.pending(plan),
                             [{"spec_id": "b_v1", "run": 1}])
            agg = json.loads(
                (Path(td) / "results-smoke.json").read_text())
            self.assertEqual(len(agg["results"]), 1)

    def test_discover_artifacts_layout(self):
        with tempfile.TemporaryDirectory() as td:
            rtl = (Path(td) / "main" / "spi_master_v1" / "run2" / "ws"
                   / "gen" / "spi_master_v1" / "rtl" / "spi_master.sv")
            rtl.parent.mkdir(parents=True)
            rtl.write_text("module spi_master; endmodule\n")
            rows = discover_artifacts(Path(td))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["group"], "main")
            self.assertEqual(rows[0]["spec_id"], "spi_master_v1")
            self.assertEqual(rows[0]["run"], 2)


if __name__ == "__main__":
    unittest.main()
