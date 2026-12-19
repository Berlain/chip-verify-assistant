`timescale 1ns / 1ps
// Smoke: known address 7'h42 must be ACKed.
module tb_addr_ack;
  integer simrun_checks = 0;
  integer simrun_errors = 0;
  logic clk, rst_n, scl_i, sda_i, sda_oe, stretch_o, timeout_o, busy_o, ack_ok_o;
  logic [7:0] last_byte_o;
  logic acked;

  i2c_lite_target #(
      .ADDR(7'h42),
      .STRETCH_CYCLES(4),
      .TIMEOUT_CYCLES(16)
  ) dut (
      .clk(clk), .rst_n(rst_n), .scl_i(scl_i), .sda_i(sda_i),
      .sda_oe(sda_oe), .stretch_o(stretch_o), .timeout_o(timeout_o),
      .busy_o(busy_o), .last_byte_o(last_byte_o), .ack_ok_o(ack_ok_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  `include "i2c_lite_bfm.svh"

  initial begin
    $dumpfile("trace.vcd");
    $dumpvars(0, tb_addr_ack);
    $display("[OPENSIM] test=test_addr_ack");
    $display("[OPENSIM] dut=sim/rtl/i2c_lite_target.sv");
    apply_reset();
    $display("[OPENSIM] INFO @ %0t: reset deasserted", $time);
    i2c_start();
    $display("[OPENSIM] INFO @ %0t: START", $time);
    i2c_write_byte(addr_byte(7'h42, 1'b0));
    $display("[OPENSIM] INFO @ %0t: ADDR byte=0x%02h", $time, addr_byte(7'h42, 1'b0));
    i2c_sample_ack(acked);
    $display("[OPENSIM] INFO @ %0t: ACK slot sda_oe=%0d ack_ok_o=%0d last_byte=0x%02h",
             $time, acked, ack_ok_o, last_byte_o);
    if (!acked) begin
      $display("[OPENSIM] ERROR @ %0t: expected ACK (sda_oe=1) after addr 0x42, got sda_oe=%0d",
               $time, acked);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_addr_ack");
      #20 $finish;
    end
    if (last_byte_o != 8'h84) begin
      $display("[OPENSIM] ERROR @ %0t: last_byte_o=0x%02h, expected 0x84", $time, last_byte_o);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_addr_ack");
      #20 $finish;
    end
    i2c_stop();
    simrun_checks = simrun_checks + 1; $display("[OPENSIM] PASS test_addr_ack");
    #20 $finish;
  end

  initial begin
    #100000;
    $display("[OPENSIM] ERROR @ %0t: timeout, test did not finish", $time);
    simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_addr_ack");
    $finish;
  end
endmodule
