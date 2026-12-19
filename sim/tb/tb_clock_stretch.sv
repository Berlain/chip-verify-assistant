`timescale 1ns / 1ps
// After a matching-address ACK, stretch_o must go high, then clear
// after STRETCH_CYCLES, without a timeout.
module tb_clock_stretch;
  integer simrun_checks = 0;
  integer simrun_errors = 0;
  logic clk, rst_n, scl_i, sda_i, sda_oe, stretch_o, timeout_o, busy_o, ack_ok_o;
  logic [7:0] last_byte_o;
  logic acked;
  logic seen_stretch;
  integer hold_cycles;

  i2c_lite_target #(
      .ADDR(7'h42),
      .STRETCH_CYCLES(8),
      .TIMEOUT_CYCLES(32)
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
    $dumpvars(0, tb_clock_stretch);
    $display("[OPENSIM] test=test_clock_stretch");
    $display("[OPENSIM] dut=sim/rtl/i2c_lite_target.sv");
    apply_reset();
    i2c_start();
    i2c_write_byte(addr_byte(7'h42, 1'b0));
    i2c_sample_ack(acked);
    if (!acked) begin
      $display("[OPENSIM] ERROR @ %0t: expected ACK before stretch", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
      #20 $finish;
    end
    seen_stretch = 1'b0;
    hold_cycles = 0;
    repeat (40) begin
      @(posedge clk);
      if (stretch_o) begin
        seen_stretch = 1'b1;
        hold_cycles = hold_cycles + 1;
      end
    end
    $display("[OPENSIM] INFO @ %0t: stretch seen=%0d hold_cycles=%0d timeout=%0d",
             $time, seen_stretch, hold_cycles, timeout_o);
    if (!seen_stretch) begin
      $display("[OPENSIM] ERROR @ %0t: stretch_o never asserted after ACK", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
      #20 $finish;
    end
    if (stretch_o) begin
      $display("[OPENSIM] ERROR @ %0t: stretch_o still high after wait", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
      #20 $finish;
    end
    if (timeout_o) begin
      $display("[OPENSIM] ERROR @ %0t: timeout_o set, but stretch was under limit", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
      #20 $finish;
    end
    if (hold_cycles < 4 || hold_cycles > 16) begin
      $display("[OPENSIM] ERROR @ %0t: unexpected stretch length %0d", $time, hold_cycles);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
      #20 $finish;
    end
    i2c_stop();
    simrun_checks = simrun_checks + 1; $display("[OPENSIM] PASS test_clock_stretch");
    #20 $finish;
  end

  initial begin
    #100000;
    $display("[OPENSIM] ERROR @ %0t: timeout, test did not finish", $time);
    simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_clock_stretch");
    $finish;
  end
endmodule
