`timescale 1ns / 1ps
// tb_sync_fifo -- self-checking testbench for sync_fifo.
module tb_sync_fifo;
  logic clk, rst_n, wr_en_i, rd_en_i, flag_clear_i;
  logic full_o, empty_o, overflow_o, underflow_o;
  logic [7:0] din_i, dout_o;
  logic [3:0] count_o;
  integer simrun_checks;
  integer simrun_errors;
  integer i;

  sync_fifo dut (
      .clk(clk), .rst_n(rst_n), .wr_en_i(wr_en_i), .din_i(din_i),
      .rd_en_i(rd_en_i), .flag_clear_i(flag_clear_i), .dout_o(dout_o),
      .full_o(full_o), .empty_o(empty_o), .count_o(count_o),
      .overflow_o(overflow_o), .underflow_o(underflow_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic step(input integer n);
    integer k;
    begin
      for (k = 0; k < n; k = k + 1) @(posedge clk);
      #1;
    end
  endtask

  task automatic check(input logic [7:0] actual,
                       input logic [7:0] expected, input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (actual !== expected) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: actual=%0d expected=%0d",
                 what, actual, expected);
      end
    end
  endtask

  task automatic push(input logic [7:0] value);
    begin
      din_i = value; wr_en_i = 1'b1;
      step(1);
      wr_en_i = 1'b0;
    end
  endtask

  task automatic pop_expect(input logic [7:0] expected,
                            input string what);
    begin
      rd_en_i = 1'b1;
      step(1);
      rd_en_i = 1'b0;
      check(dout_o, expected, what);
    end
  endtask

  initial begin
    simrun_checks = 0;
    simrun_errors = 0;
    rst_n = 1'b0; wr_en_i = 1'b0; rd_en_i = 1'b0;
    flag_clear_i = 1'b0; din_i = 8'h00;
    step(2);
    check({7'b0, empty_o}, 8'd1, "empty after reset");
    check({4'b0, count_o}, 8'd0, "count after reset");
    rst_n = 1'b1;

    // Basic order, full 8-bit data path.
    push(8'hA5);
    push(8'h3C);
    push(8'hFF);
    check({4'b0, count_o}, 8'd3, "count after 3 pushes");
    pop_expect(8'hA5, "first out");
    pop_expect(8'h3C, "second out");
    check({4'b0, count_o}, 8'd1, "count after 2 pops");

    // Simultaneous read+write keeps occupancy.
    din_i = 8'h81; wr_en_i = 1'b1; rd_en_i = 1'b1;
    step(1);
    wr_en_i = 1'b0; rd_en_i = 1'b0;
    check(dout_o, 8'hFF, "simultaneous read data");
    check({4'b0, count_o}, 8'd1, "simultaneous count holds");
    pop_expect(8'h81, "simultaneous write data");
    check({7'b0, empty_o}, 8'd1, "empty after drain");

    // Read while empty: underflow flag, no count change.
    rd_en_i = 1'b1;
    step(1);
    rd_en_i = 1'b0;
    check({7'b0, underflow_o}, 8'd1, "underflow set");
    check({4'b0, count_o}, 8'd0, "count after empty read");
    flag_clear_i = 1'b1;
    step(1);
    flag_clear_i = 1'b0;
    check({7'b0, underflow_o}, 8'd0, "underflow cleared");

    // Fill to full (pointers wrap during this and later phases).
    for (i = 0; i < 8; i = i + 1) push(8'h10 + i[7:0]);
    check({7'b0, full_o}, 8'd1, "full at depth");
    check({4'b0, count_o}, 8'd8, "count at full");

    // Write while full without read: overflow, data not stored.
    push(8'hEE);
    check({7'b0, overflow_o}, 8'd1, "overflow set");
    check({4'b0, count_o}, 8'd8, "count after overflow write");
    flag_clear_i = 1'b1;
    step(1);
    flag_clear_i = 1'b0;
    check({7'b0, overflow_o}, 8'd0, "overflow cleared");

    // Full with simultaneous read+write: both accepted, no overflow,
    // occupancy holds, new data lands at the tail.
    din_i = 8'h99; wr_en_i = 1'b1; rd_en_i = 1'b1;
    step(1);
    wr_en_i = 1'b0; rd_en_i = 1'b0;
    check(dout_o, 8'h10, "full simultaneous read data");
    check({4'b0, count_o}, 8'd8, "full simultaneous count holds");
    check({7'b0, overflow_o}, 8'd0, "no overflow on full simultaneous");
    for (i = 1; i < 8; i = i + 1)
      pop_expect(8'h10 + i[7:0], "drain order after wrap");
    pop_expect(8'h99, "tail data after full simultaneous");
    check({7'b0, empty_o}, 8'd1, "empty at end");

    // Second wrap round: order survives pointer wrap again.
    for (i = 0; i < 8; i = i + 1) push(8'hC0 + i[7:0]);
    for (i = 0; i < 8; i = i + 1)
      pop_expect(8'hC0 + i[7:0], "second wrap order");
    check({7'b0, empty_o}, 8'd1, "empty after second wrap");

    $display("tb_sync_fifo done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #200000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_sync_fifo watchdog timeout");
    $finish;
  end
endmodule
