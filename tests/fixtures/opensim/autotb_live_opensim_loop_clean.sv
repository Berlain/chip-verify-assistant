`timescale 1ns/1ps
// verilator lint_off UNUSED
`include "i2c_lite_bfm.svh"

module tb_generated_smoke;
  logic clk, rst_n, scl_i, sda_i;
  logic sda_oe, stretch_o, timeout_o, busy_o, ack_ok_o;
  logic [7:0] last_byte_o;

  i2c_lite_target dut (
    .clk(clk), .rst_n(rst_n), .scl_i(scl_i), .sda_i(sda_i),
    .sda_oe(sda_oe), .stretch_o(stretch_o), .timeout_o(timeout_o),
    .busy_o(busy_o), .last_byte_o(last_byte_o), .ack_ok_o(ack_ok_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic tb_i2c_start();
    @(posedge clk); #1; sda_i = 1'b0;
    @(posedge clk); #1; scl_i = 1'b0;
  endtask

  task automatic tb_i2c_bit(input logic b);
    @(posedge clk); #1; sda_i = b;
    @(posedge clk); #1; scl_i = 1'b1;
    @(posedge clk); #1; scl_i = 1'b0;
  endtask

  task automatic tb_i2c_stop();
    @(posedge clk); #1; scl_i = 1'b1;
    @(posedge clk); #1; sda_i = 1'b0;
    @(posedge clk); #1; sda_i = 1'b1;
    @(posedge clk); #1; scl_i = 1'b0;
  endtask

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, tb_generated_smoke);
    rst_n = 1'b0; scl_i = 1'b1; sda_i = 1'b1;
    repeat (4) @(posedge clk);
    rst_n = 1'b1;
    repeat (2) @(posedge clk);

    tb_i2c_start();
    // 7'h42 + W = 8'h84
    tb_i2c_bit(1'b1);
    tb_i2c_bit(1'b0);
    tb_i2c_bit(1'b0);
    tb_i2c_bit(1'b0);
    tb_i2c_bit(1'b0);
    tb_i2c_bit(1'b1);
    tb_i2c_bit(1'b0);
    tb_i2c_bit(1'b0);

    @(posedge clk); #1; scl_i = 1'b1;
    @(posedge clk); #1;
    if (sda_oe !== 1'b1) begin
      $display("[OPENSIM] FAIL test_generated_smoke");
      $finish;
    end
    $display("[OPENSIM] INFO ACK observed on sda_oe");

    @(posedge clk); #1; scl_i = 1'b0;
    repeat (10) @(posedge clk);
    tb_i2c_stop();
    repeat (2) @(posedge clk);
    $display("[OPENSIM] PASS test_generated_smoke");
    $finish;
  end
endmodule