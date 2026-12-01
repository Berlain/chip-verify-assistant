`timescale 1ns/1ps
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
    rst_ni = 1'b0; we_i = 1'b0; wdata_i = 8'h00;
    repeat (2) @(posedge clk_i);
    rst_ni = 1'b1;
    repeat (2) @(posedge clk_i);
    @(negedge clk_i);
    wdata_i = 8'hA5;
    we_i = 1'b1;
    @(posedge clk_i);
    @(negedge clk_i);
    we_i = 1'b0;
    repeat (2) @(posedge clk_i);
    if (rdata_o !== 8'hA5) begin
      $display("[OPENSIM] FAIL test_generated_smoke");
      $finish;
    end
    $display("[OPENSIM] PASS test_generated_smoke");
    $finish;
  end
endmodule
