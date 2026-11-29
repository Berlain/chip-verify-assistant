`timescale 1ns / 1ps
// Deterministic opensim auto-TB template for the byte_reg teaching DUT.
// Protocol-specific smoke: reset, write 8'hA5, read it back. Not a UVM generator.
module {{TOP}};
{{SIGNALS}}

  {{DUT}} dut (
{{CONNECTIONS}}
  );

  initial clk_i = 1'b0;
  always #5 clk_i = ~clk_i;

  `include "byte_reg_bfm.svh"

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, {{TOP}});
    $display("[OPENSIM] test=test_generated_smoke");
    $display("[OPENSIM] dut={{DUT_PATH}}");
    apply_reset();
    write_byte(8'hA5);
    tick(2);
    if (rdata_o !== 8'hA5) begin
      $display("[OPENSIM] ERROR @ %0t: expected rdata_o=0xA5, got 0x%02h", $time, rdata_o);
      $display("[OPENSIM] FAIL test_generated_smoke");
      #20 $finish;
    end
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
