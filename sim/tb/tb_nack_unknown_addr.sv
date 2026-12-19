`timescale 1ns / 1ps
// Unknown address 7'h13 must be NACKed (sda_oe stays 0).
module tb_nack_unknown_addr;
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
    $dumpvars(0, tb_nack_unknown_addr);
    $display("[OPENSIM] test=test_nack_unknown_addr");
    $display("[OPENSIM] dut=sim/rtl/i2c_lite_target.sv");
    apply_reset();
    $display("[OPENSIM] INFO @ %0t: reset deasserted", $time);
    i2c_start();
    i2c_write_byte(addr_byte(7'h13, 1'b0));
    $display("[OPENSIM] INFO @ %0t: ADDR byte=0x%02h (unknown)", $time, addr_byte(7'h13, 1'b0));
    i2c_sample_ack(acked);
    $display("[OPENSIM] INFO @ %0t: ACK slot sda_oe=%0d", $time, acked);
    if (acked) begin
      $display("[OPENSIM] ERROR @ %0t: expected NACK for addr 0x13, got ACK", $time);
      simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_nack_unknown_addr");
      #20 $finish;
    end
    i2c_stop();
    simrun_checks = simrun_checks + 1; $display("[OPENSIM] PASS test_nack_unknown_addr");
    #20 $finish;
  end

  initial begin
    #100000;
    $display("[OPENSIM] ERROR @ %0t: timeout, test did not finish", $time);
    simrun_errors = simrun_errors + 1; $display("[OPENSIM] FAIL test_nack_unknown_addr");
    $finish;
  end
endmodule
