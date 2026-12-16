`timescale 1ns / 1ps
// tb_counter -- simrun testbench contract example: expose integer
// simrun_checks / simrun_errors, count assertions, then $finish.
// The harness wrapper reads the counters in its final block and
// produces the nonce verdict marker; this file never prints it.
module tb_counter;
  logic clk, rst_n, en_i, overflow_o;
  logic [7:0] count_o;
  integer simrun_checks;
  integer simrun_errors;

  counter dut (
      .clk(clk), .rst_n(rst_n), .en_i(en_i),
      .count_o(count_o), .overflow_o(overflow_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic check(input logic [7:0] expected, input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (count_o !== expected) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: count_o=%0d expected=%0d", what, count_o, expected);
      end
    end
  endtask

  initial begin
    simrun_checks = 0;
    simrun_errors = 0;
    rst_n = 1'b0;
    en_i = 1'b1;
    repeat (2) @(posedge clk);
    #1 rst_n = 1'b1;
    repeat (4) @(posedge clk);
    #1 check(8'd4, "count after 4 enabled cycles");
    en_i = 1'b0;
    repeat (3) @(posedge clk);
    #1 check(8'd4, "count holds while disabled");
    $display("tb_counter done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #100000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_counter watchdog timeout");
    $finish;
  end
endmodule
