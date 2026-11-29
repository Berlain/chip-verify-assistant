`timescale 1ns/1ps
`include "i2c_lite_bfm.svh"

module tb_generated_smoke;
  logic clk, rst_n, scl_i, sda_i;
  logic sda_oe, stretch_o, timeout_o, busy_o, ack_ok_o;
  logic [7:0] last_byte_o;
  localparam logic [7:0] ADDR_W = {7'h42, 1'b0};
  int unsigned errors;

  i2c_lite_target dut (
    .clk(clk), .rst_n(rst_n), .scl_i(scl_i), .sda_i(sda_i),
    .sda_oe(sda_oe), .stretch_o(stretch_o), .timeout_o(timeout_o),
    .busy_o(busy_o), .last_byte_o(last_byte_o), .ack_ok_o(ack_ok_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic wait_neg(); @(negedge clk); endtask
  task automatic wait_pos(); @(posedge clk); #1; endtask

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, tb_generated_smoke);
    errors = 0;
    rst_n = 1'b0; scl_i = 1'b1; sda_i = 1'b1;
    wait_neg(); rst_n = 1'b1;
    wait_pos(); wait_neg();

    $display("[OPENSIM] send START");
    wait_neg(); sda_i = 1'b0;
    wait_pos();
    wait_neg(); scl_i = 1'b0;

    $display("[OPENSIM] send address 7'h42 W");
    for (int i = 7; i >= 0; i = i - 1) begin
      wait_neg(); sda_i = ADDR_W[i];
      wait_neg(); scl_i = 1'b1;
      wait_pos();
      wait_neg(); scl_i = 1'b0;
    end

    wait_pos();
    if (sda_oe !== 1'b1) begin
      $display("[OPENSIM] ERROR: sda_oe not asserted after first SCL fall");
      errors = errors + 1;
    end else begin
      $display("[OPENSIM] ACK observed on sda_oe");
    end

    wait_neg(); scl_i = 1'b1;
    wait_pos();
    if (sda_oe !== 1'b1) begin
      $display("[OPENSIM] ERROR: sda_oe not held during ACK pulse");
      errors = errors + 1;
    end

    wait_neg(); scl_i = 1'b0;
    wait_pos();
    if (sda_oe !== 1'b0) begin
      $display("[OPENSIM] ERROR: sda_oe not released after second SCL fall");
      errors = errors + 1;
    end

    wait_neg(); scl_i = 1'b1; sda_i = 1'b0;
    wait_pos();
    wait_neg(); sda_i = 1'b1;
    wait_pos();
    $display("[OPENSIM] send STOP");

    if (busy_o !== 1'b0) begin
      $display("[OPENSIM] ERROR: busy_o not deasserted after STOP");
      errors = errors + 1;
    end
    if (sda_oe !== 1'b0) begin
      $display("[OPENSIM] ERROR: sda_oe not deasserted after STOP");
      errors = errors + 1;
    end
    if (ack_ok_o !== 1'b1) begin
      $display("[OPENSIM] ERROR: ack_ok_o not set for address 7'h42");
      errors = errors + 1;
    end
    if (last_byte_o !== 8'h84) begin
      $display("[OPENSIM] ERROR: last_byte_o expected 84, got %0h", last_byte_o);
      errors = errors + 1;
    end
    if (stretch_o !== 1'b0) begin
      $display("[OPENSIM] ERROR: stretch_o not deasserted after STOP");
      errors = errors + 1;
    end
    if (timeout_o !== 1'b0) begin
      $display("[OPENSIM] ERROR: timeout_o asserted during smoke test");
      errors = errors + 1;
    end

    if (errors == 0) $display("[OPENSIM] PASS test_generated_smoke");
    else $display("[OPENSIM] FAIL test_generated_smoke");
    $finish;
  end
endmodule