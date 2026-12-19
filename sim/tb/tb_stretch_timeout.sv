`timescale 1ns / 1ps
// When STRETCH_CYCLES exceeds TIMEOUT_CYCLES, timeout_o must rise
// and stretch must eventually release.
module tb_stretch_timeout;
  integer simrun_checks = 0;
  integer simrun_errors = 0;
  logic clk, rst_n, scl_i, sda_i, sda_oe, stretch_o, timeout_o, busy_o, ack_ok_o;
  logic [7:0] last_byte_o;
  logic acked;
  logic seen_timeout;

  i2c_lite_target #(
      .ADDR(7'h42),
      .STRETCH_CYCLES(20),
      .TIMEOUT_CYCLES(8)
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
    $dumpvars(0, tb_stretch_timeout);
    $display("[OPENSIM] test=test_stretch_timeout");
    $display("[OPENSIM] dut=sim/rtl/i2c_lite_target.sv");
    apply_reset();
    i2c_start();
    i2c_write_byte(addr_byte(7'h42, 1'b0));
    i2c_sample_ack(acked);
    if (!acked) begin
      $display("[OPENSIM] ERROR @ %0t: expected ACK before stretch timeout check", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_stretch_timeout");
      #20 $finish;
    end
    seen_timeout = 1'b0;
    repeat (40) begin
      @(posedge clk);
      if (timeout_o) seen_timeout = 1'b1;
    end
    $display("[OPENSIM] INFO @ %0t: timeout_o seen=%0d stretch_o=%0d",
             $time, seen_timeout, stretch_o);
    if (!seen_timeout) begin
      $display("[OPENSIM] ERROR @ %0t: timeout_o never asserted (STRETCH=20 TIMEOUT=8)", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_stretch_timeout");
      #20 $finish;
    end
    if (stretch_o) begin
      $display("[OPENSIM] ERROR @ %0t: stretch_o still high after timeout release", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_stretch_timeout");
      #20 $finish;
    end
    i2c_stop();
    simrun_checks = simrun_checks + 1; $display("[OPENSIM] PASS test_stretch_timeout");
    #20 $finish;
  end

  initial begin
    #100000;
    $display("[OPENSIM] ERROR @ %0t: timeout, test did not finish", $time);
    simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_stretch_timeout");
    $finish;
  end
endmodule
