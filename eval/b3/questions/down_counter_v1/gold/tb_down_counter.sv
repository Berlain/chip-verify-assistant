`timescale 1ns / 1ps
// tb_down_counter -- gold self-checking TB for down_counter_v1.
module tb_down_counter;
  logic clk, rst_n, en_i, load_i, zero_clear_i;
  logic [3:0] prescale_i;
  logic [7:0] load_data_i, count_o;
  logic zero_o, zero_flag_o, borrow_o;
  integer simrun_checks;
  integer simrun_errors;
  integer borrow_pulses;

  down_counter dut (
      .clk(clk), .rst_n(rst_n), .en_i(en_i), .prescale_i(prescale_i),
      .load_i(load_i), .load_data_i(load_data_i),
      .zero_clear_i(zero_clear_i), .count_o(count_o),
      .zero_o(zero_o), .zero_flag_o(zero_flag_o), .borrow_o(borrow_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  // Count borrow pulses sampled at edges (value held during the cycle).
  always @(posedge clk) if (borrow_o === 1'b1) borrow_pulses = borrow_pulses + 1;

  task automatic step(input integer n);
    integer i;
    begin
      for (i = 0; i < n; i = i + 1) @(posedge clk);
      #1;
    end
  endtask

  task automatic check_count(input integer expected, input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (count_o !== expected[7:0]) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: count_o=%0d expected=%0d", what, count_o, expected);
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

  task automatic do_load(input integer value);
    begin
      load_data_i = value[7:0];
      load_i = 1'b1;
      step(1);
      load_i = 1'b0;
    end
  endtask

  initial begin
    simrun_checks = 0; simrun_errors = 0; borrow_pulses = 0;
    rst_n = 1'b0; en_i = 1'b0; prescale_i = '0;
    load_i = 1'b0; load_data_i = '0; zero_clear_i = 1'b0;
    step(2);
    check_count(0, "count after reset");
    check_flag(zero_o, 1'b1, "zero level after reset");
    check_flag(zero_flag_o, 1'b0, "zero flag after reset");
    check_flag(borrow_o, 1'b0, "borrow after reset");
    rst_n = 1'b1;

    // Load while disabled, then prescale 0 decrement and hold.
    do_load(10);
    check_count(10, "load while disabled");
    check_flag(zero_o, 1'b0, "zero level low at nonzero count");
    en_i = 1'b1;
    step(4);
    check_count(6, "count after 4 enabled cycles");
    en_i = 1'b0;
    step(3);
    check_count(6, "count holds while disabled");
    check_flag(borrow_o, 1'b0, "borrow low while counting down");

    // Walk to zero: flag set on landing, zero level high, no borrow yet.
    en_i = 1'b1;
    step(5);
    check_count(1, "count at one");
    check_flag(zero_flag_o, 1'b0, "zero flag before landing on zero");
    step(1);
    check_count(0, "count lands on zero");
    check_flag(zero_o, 1'b1, "zero level at zero");
    check_flag(zero_flag_o, 1'b1, "zero flag set on landing");
    check_flag(borrow_o, 1'b0, "no borrow on landing on zero");
    en_i = 1'b0;
    step(2);
    check_flag(zero_flag_o, 1'b1, "zero flag sticky while disabled");

    // Borrow wrap 0 -> 255, one-cycle pulse, flag stays set.
    en_i = 1'b1;
    step(1);
    check_count(255, "borrow wrap to all ones");
    check_flag(borrow_o, 1'b1, "borrow pulses on wrap");
    check_flag(zero_o, 1'b0, "zero level drops after wrap");
    check_flag(zero_flag_o, 1'b1, "zero flag sticky across borrow");
    step(1);
    check_count(254, "counting continues after wrap");
    check_flag(borrow_o, 1'b0, "borrow pulse lasts one cycle");
    en_i = 1'b0;

    // Clear the sticky flag; loading zero does not set it.
    zero_clear_i = 1'b1;
    step(1);
    zero_clear_i = 1'b0;
    check_flag(zero_flag_o, 1'b0, "zero flag after clear");
    do_load(0);
    check_count(0, "load zero value");
    check_flag(zero_o, 1'b1, "zero level after load zero");
    check_flag(zero_flag_o, 1'b0, "load zero does not set zero flag");
    check_flag(borrow_o, 1'b0, "load zero does not pulse borrow");

    // Prescale 2 from zero: no wrap before the decrement event,
    // borrow exactly on the third enabled cycle; phase preserved
    // across disabled cycles.
    prescale_i = 2;
    en_i = 1'b1;
    step(2);
    check_count(0, "zero held before prescaled event");
    check_flag(borrow_o, 1'b0, "no early borrow with prescale");
    en_i = 1'b0;
    step(3);
    check_count(0, "phase held while disabled");
    en_i = 1'b1;
    step(1);
    check_count(255, "prescaled borrow wrap");
    check_flag(borrow_o, 1'b1, "borrow on prescaled event");
    step(3);
    check_count(254, "second prescaled decrement");
    check_flag(borrow_o, 1'b0, "borrow low after prescaled pulse");
    en_i = 1'b0;

    // Load wins over enable; load restarts the prescale phase.
    prescale_i = 0;
    en_i = 1'b1;
    do_load(100);
    check_count(100, "load priority over enable");
    step(1);
    check_count(99, "decrement resumes after load");
    en_i = 1'b0;
    prescale_i = 2;
    en_i = 1'b1;
    step(2);
    check_count(99, "phase running before reload");
    do_load(10);
    check_count(10, "reload value");
    step(2);
    check_count(10, "no early decrement after reload");
    step(1);
    check_count(9, "decrement after full interval post reload");
    en_i = 1'b0;

    // zero_clear wins over a decrement landing on zero.
    prescale_i = 0;
    do_load(1);
    en_i = 1'b1;
    zero_clear_i = 1'b1;
    step(1);
    zero_clear_i = 1'b0;
    en_i = 1'b0;
    check_count(0, "landing on zero under clear");
    check_flag(zero_flag_o, 1'b0, "clear wins over zero set");

    // Load with zero_clear clears a set flag in the same cycle.
    en_i = 1'b1;
    do_load(1);
    step(1);
    en_i = 1'b0;
    check_flag(zero_flag_o, 1'b1, "zero flag set again");
    zero_clear_i = 1'b1;
    do_load(10);
    zero_clear_i = 1'b0;
    check_count(10, "load with zero clear value");
    check_flag(zero_flag_o, 1'b0, "zero flag cleared by load plus clear");

    // Exactly two borrow pulses happened in the whole run.
    simrun_checks = simrun_checks + 1;
    if (borrow_pulses !== 2) begin
      simrun_errors = simrun_errors + 1;
      $display("ERROR borrow pulse count: actual=%0d expected=2", borrow_pulses);
    end

    // Asynchronous reset between edges, then counting resumes
    // (first decrement from 0 wraps, prescale 0).
    do_load(42);
    @(negedge clk);
    rst_n = 1'b0;
    #1;
    check_count(0, "async reset clears count");
    check_flag(zero_o, 1'b1, "async reset zero level");
    check_flag(zero_flag_o, 1'b0, "async reset clears zero flag");
    check_flag(borrow_o, 1'b0, "async reset clears borrow");
    step(1);
    @(negedge clk);
    rst_n = 1'b1;
    do_load(3);
    en_i = 1'b1;
    step(1);
    check_count(2, "decrement resumes after reset release");
    en_i = 1'b0;

    $display("tb_down_counter done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #200000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_down_counter watchdog timeout");
    $finish;
  end
endmodule
