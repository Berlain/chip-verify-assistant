`timescale 1ns/1ps
`include "byte_reg_bfm.svh"

module tb_generated_smoke;
  logic clk_i, rst_ni, we_i;
  logic [7:0] wdata_i, rdata_o;

  byte_reg dut (
    .clk_i(clk_i), .rst_ni(rst_ni), .we_i(we_i),
    .wdata_i(wdata_i), .rdata_o(rdata_o)
  );

  initial clk_i = 1'b0;
  always #5 clk_i = ~clk_i;

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, tb_generated_smoke);
    apply_reset();
    write_byte(8'hA5);
    tick(2);
    if (rdata_o !== 8'hA5) begin
      $display("[OPENSIM] FAIL test_generated_smoke");
      $finish;
    end
    $display("[OPENSIM] PASS test_generated_smoke");
    $finish;
  end
endmodule
