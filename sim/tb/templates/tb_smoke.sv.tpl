`timescale 1ns / 1ps
// Deterministic opensim auto-TB template. Filled from DUT ports; no API required.
// Prototype only: produces a compilable address-ACK smoke test for i2c_lite_target
// (or a DUT with the same bit-level I2C-like ports). Not a general UVM generator.
module {{TOP}};
{{SIGNALS}}
  logic acked;

  {{DUT}} #(
      .ADDR(7'h42),
      .STRETCH_CYCLES(4),
      .TIMEOUT_CYCLES(16),
      .SEED_BUG_INVERT_ADDR(1'b0)
  ) dut (
{{CONNECTIONS}}
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  `include "i2c_lite_bfm.svh"

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, {{TOP}});
    $display("[OPENSIM] test=test_generated_smoke");
    $display("[OPENSIM] dut={{DUT_PATH}}");
    apply_reset();
    $display("[OPENSIM] INFO @ %0t: reset deasserted", $time);
    i2c_start();
    $display("[OPENSIM] INFO @ %0t: START", $time);
    i2c_write_byte(addr_byte(7'h42, 1'b0));
    $display("[OPENSIM] INFO @ %0t: ADDR byte=0x%02h", $time, addr_byte(7'h42, 1'b0));
    i2c_sample_ack(acked);
    $display("[OPENSIM] INFO @ %0t: ACK slot sda_oe=%0d", $time, acked);
    if (!acked) begin
      $display("[OPENSIM] ERROR @ %0t: expected ACK after addr 0x42, got sda_oe=%0d",
               $time, acked);
      $display("[OPENSIM] FAIL test_generated_smoke");
      #20 $finish;
    end
    i2c_stop();
    $display("[OPENSIM] PASS test_generated_smoke");
    #20 $finish;
  end

  initial begin
    #100000;
    $display("[OPENSIM] ERROR @ %0t: timeout, test did not finish", $time);
    $display("[OPENSIM] FAIL test_generated_smoke");
    $finish;
  end
endmodule
