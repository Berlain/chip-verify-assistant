`timescale 1ns / 1ps
// tb_prog_counter -- self-checking testbench for prog_counter.
// Exposes simrun_checks / simrun_errors per the simrun contract.
module tb_prog_counter;
  logic clk, rst_n, en_i, load_i, irq_clear_i, terminal_o, irq_o;
  logic [3:0] prescale_i;
  logic [7:0] load_data_i, count_o;
  integer simrun_checks;
  integer simrun_errors;

  prog_counter dut (
      .clk(clk), .rst_n(rst_n), .en_i(en_i), .prescale_i(prescale_i),
      .load_i(load_i), .load_data_i(load_data_i),
      .irq_clear_i(irq_clear_i), .count_o(count_o),
      .terminal_o(terminal_o), .irq_o(irq_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic step(input integer n);
    integer i;
    begin
      for (i = 0; i < n; i = i + 1) @(posedge clk);
      #1;
    end
  endtask

  task automatic check_count(input logic [7:0] expected,
                             input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (count_o !== expected) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: count_o=%0d expected=%0d",
                 what, count_o, expected);
      end
    end
  endtask

  task automatic check_flag(input logic actual, input logic expected,
                            input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (actual !== expected) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: actual=%b expected=%b", what, actual, expected);
      end
    end
  endtask

  task automatic do_load(input logic [7:0] value);
    begin
      load_data_i = value;
      load_i = 1'b1;
      step(1);
      load_i = 1'b0;
    end
  endtask

  initial begin
    simrun_checks = 0;
    simrun_errors = 0;
    rst_n = 1'b0; en_i = 1'b0; prescale_i = 4'd0;
    load_i = 1'b0; load_data_i = 8'h00; irq_clear_i = 1'b0;
    step(2);
    check_count(8'd0, "count after reset");
    check_flag(irq_o, 1'b0, "irq after reset");
    rst_n = 1'b1;

    // prescale 0: one count per enabled cycle, hold while disabled.
    en_i = 1'b1;
    step(4);
    check_count(8'd4, "count after 4 enabled cycles");
    en_i = 1'b0;
    step(3);
    check_count(8'd4, "count holds while disabled");

    // Load near terminal, walk to 0xFF, then wrap sets irq.
    do_load(8'd250);
    check_count(8'd250, "count after load");
    en_i = 1'b1;
    step(5);
    check_count(8'd255, "count at terminal");
    check_flag(terminal_o, 1'b1, "terminal at 255");
    check_flag(irq_o, 1'b0, "irq before wrap");
    step(1);
    check_count(8'd0, "count after wrap");
    check_flag(irq_o, 1'b1, "irq after wrap");
    en_i = 1'b0;
    irq_clear_i = 1'b1;
    step(1);
    irq_clear_i = 1'b0;
    check_flag(irq_o, 1'b0, "irq after clear");

    // prescale 2: tick every third enabled cycle.
    prescale_i = 4'd2;
    do_load(8'd0);
    en_i = 1'b1;
    step(2);
    check_count(8'd0, "no tick before prescale elapsed");
    step(1);
    check_count(8'd1, "first prescaled tick");
    step(3);
    check_count(8'd2, "second prescaled tick");
    en_i = 1'b0;

    // Load wins over enable in the same cycle.
    prescale_i = 4'd0;
    en_i = 1'b1;
    do_load(8'd100);
    check_count(8'd100, "load priority over enable");
    step(1);
    check_count(8'd101, "count resumes after load");
    en_i = 1'b0;

    // Sitting at 0xFF with prescale: no wrap/irq before the tick.
    prescale_i = 4'd3;
    do_load(8'd255);
    en_i = 1'b1;
    step(2);
    check_count(8'd255, "terminal held before tick");
    check_flag(irq_o, 1'b0, "no irq before wrap tick");
    step(2);
    check_count(8'd0, "wrap on tick");
    check_flag(irq_o, 1'b1, "irq on wrap tick");
    en_i = 1'b0;
    irq_clear_i = 1'b1;
    step(1);
    irq_clear_i = 1'b0;

    // Load clears the prescale divider: after load, first tick needs
    // the full prescale interval again.
    prescale_i = 4'd2;
    do_load(8'd0);
    en_i = 1'b1;
    step(2);              // divider now at 2, no tick yet
    check_count(8'd0, "divider running before reload");
    do_load(8'd10);       // en still 1; load wins and clears divider
    check_count(8'd10, "reload value");
    step(2);
    check_count(8'd10, "no early tick after reload");
    step(1);
    check_count(8'd11, "tick after full interval post reload");
    en_i = 1'b0;

    $display("tb_prog_counter done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #200000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_prog_counter watchdog timeout");
    $finish;
  end
endmodule
