`timescale 1ns / 1ps
// tb_sync_fifo_af -- gold self-checking TB for sync_fifo_af_v1
// (DEPTH=8, ALMOST_FULL_LEVEL=6, ALMOST_EMPTY_LEVEL=2).
module tb_sync_fifo_af;
  logic clk, rst_n, wr_en_i, rd_en_i, flag_clear_i;
  logic [7:0] din_i, dout_o;
  logic full_o, empty_o, almost_full_o, almost_empty_o;
  logic [3:0] count_o;
  logic overflow_o, underflow_o;
  integer simrun_checks;
  integer simrun_errors;
  integer i;

  sync_fifo_af dut (
      .clk(clk), .rst_n(rst_n), .wr_en_i(wr_en_i), .din_i(din_i),
      .rd_en_i(rd_en_i), .flag_clear_i(flag_clear_i), .dout_o(dout_o),
      .full_o(full_o), .empty_o(empty_o),
      .almost_full_o(almost_full_o), .almost_empty_o(almost_empty_o),
      .count_o(count_o), .overflow_o(overflow_o),
      .underflow_o(underflow_o)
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

  task automatic check_val(input integer actual, input integer expected,
                           input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (actual !== expected) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: actual=%0d expected=%0d", what, actual, expected);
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

  task automatic push(input integer value);
    begin
      din_i = value[7:0]; wr_en_i = 1'b1;
      step(1);
      wr_en_i = 1'b0;
    end
  endtask

  task automatic pop;
    begin
      rd_en_i = 1'b1;
      step(1);
      rd_en_i = 1'b0;
    end
  endtask

  task automatic both(input integer value);
    begin
      din_i = value[7:0]; wr_en_i = 1'b1; rd_en_i = 1'b1;
      step(1);
      wr_en_i = 1'b0; rd_en_i = 1'b0;
    end
  endtask

  task automatic clear_flags;
    begin
      flag_clear_i = 1'b1;
      step(1);
      flag_clear_i = 1'b0;
    end
  endtask

  initial begin
    simrun_checks = 0; simrun_errors = 0;
    rst_n = 1'b0; wr_en_i = 1'b0; rd_en_i = 1'b0;
    flag_clear_i = 1'b0; din_i = '0;
    step(2);
    check_val(count_o, 0, "count after reset");
    check_flag(empty_o, 1'b1, "empty after reset");
    check_flag(full_o, 1'b0, "not full after reset");
    check_flag(almost_empty_o, 1'b1, "almost empty after reset");
    check_flag(almost_full_o, 1'b0, "not almost full after reset");
    check_val(dout_o, 0, "dout after reset");
    check_flag(overflow_o, 1'b0, "overflow after reset");
    check_flag(underflow_o, 1'b0, "underflow after reset");
    rst_n = 1'b1;

    // Empty read: underflow, nothing else changes; then clear.
    pop;
    check_flag(underflow_o, 1'b1, "underflow set on empty read");
    check_val(count_o, 0, "count after empty read");
    check_val(dout_o, 0, "dout holds after empty read");
    step(1);
    check_flag(underflow_o, 1'b1, "underflow sticky");
    clear_flags;
    check_flag(underflow_o, 1'b0, "underflow cleared");

    // Almost-empty threshold upward: high at 1 and 2, low at 3.
    push(8'hA1);
    check_val(count_o, 1, "count after 1 push");
    check_flag(almost_empty_o, 1'b1, "almost empty at count 1");
    check_flag(empty_o, 1'b0, "not empty at count 1");
    push(8'hA2);
    check_flag(almost_empty_o, 1'b1, "almost empty at threshold 2");
    push(8'hA3);
    check_val(count_o, 3, "count after 3 pushes");
    check_flag(almost_empty_o, 1'b0, "almost empty drops above threshold");
    check_flag(almost_full_o, 1'b0, "not almost full at count 3");
    check_val(dout_o, 0, "dout holds during writes");

    // Pop back down across the almost-empty threshold.
    pop;
    check_val(dout_o, 8'hA1, "first out");
    check_val(count_o, 2, "count after pop to threshold");
    check_flag(almost_empty_o, 1'b1, "almost empty returns at threshold");

    // Almost-full threshold upward: low at 5, high at 6, 7 and full.
    push(8'hA4); push(8'hA5); push(8'hA6);
    check_val(count_o, 5, "count below almost full threshold");
    check_flag(almost_full_o, 1'b0, "almost full low below threshold");
    check_flag(almost_empty_o, 1'b0, "both almost flags low mid range");
    push(8'hA7);
    check_val(count_o, 6, "count at almost full threshold");
    check_flag(almost_full_o, 1'b1, "almost full at threshold 6");
    push(8'hA8);
    check_flag(almost_full_o, 1'b1, "almost full above threshold");
    check_flag(full_o, 1'b0, "not full at count 7");
    push(8'hA9);
    check_val(count_o, 8, "count at full");
    check_flag(full_o, 1'b1, "full at depth");
    check_flag(almost_full_o, 1'b1, "almost full at full");
    check_flag(empty_o, 1'b0, "not empty at full");

    // Overflow write dropped, sticky; clear wins over raising.
    push(8'hEE);
    check_flag(overflow_o, 1'b1, "overflow set on full write");
    check_val(count_o, 8, "count after overflow write");
    step(1);
    check_flag(overflow_o, 1'b1, "overflow sticky");
    flag_clear_i = 1'b1;
    push(8'hEF);
    flag_clear_i = 1'b0;
    check_flag(overflow_o, 1'b0, "clear wins over overflow set");
    check_val(count_o, 8, "count after clear plus overflow write");

    // Simultaneous read/write at full: both accepted, no overflow.
    both(8'hB9);
    check_val(dout_o, 8'hA2, "full simultaneous read data");
    check_val(count_o, 8, "full simultaneous count holds");
    check_flag(full_o, 1'b1, "still full after full simultaneous");
    check_flag(overflow_o, 1'b0, "no overflow on full simultaneous");

    // Drain in order; thresholds fall in the downward direction.
    pop; check_val(dout_o, 8'hA3, "drain order A3");
    pop; check_val(dout_o, 8'hA4, "drain order A4");
    check_val(count_o, 6, "count back at almost full threshold");
    check_flag(almost_full_o, 1'b1, "almost full still high at 6 draining");
    pop; check_val(dout_o, 8'hA5, "drain order A5");
    check_flag(almost_full_o, 1'b0, "almost full drops below threshold");
    pop; check_val(dout_o, 8'hA6, "drain order A6");
    pop; check_val(dout_o, 8'hA7, "drain order A7");
    check_val(count_o, 3, "count above almost empty draining");
    check_flag(almost_empty_o, 1'b0, "almost empty low above threshold draining");
    pop; check_val(dout_o, 8'hA8, "drain order A8");
    check_flag(almost_empty_o, 1'b1, "almost empty returns draining");
    pop; check_val(dout_o, 8'hA9, "drain order A9");
    pop; check_val(dout_o, 8'hB9, "tail data after full simultaneous");
    check_val(count_o, 0, "count empty after drain");
    check_flag(empty_o, 1'b1, "empty after drain");
    check_flag(almost_empty_o, 1'b1, "almost empty at empty");
    step(2);
    check_val(dout_o, 8'hB9, "dout holds after drain");

    // Simultaneous read/write while empty: write only, underflow.
    both(8'hC1);
    check_val(count_o, 1, "empty simultaneous stores write");
    check_flag(underflow_o, 1'b1, "empty simultaneous underflow");
    check_val(dout_o, 8'hB9, "empty simultaneous dout holds");
    pop;
    check_val(dout_o, 8'hC1, "empty simultaneous data read back");
    clear_flags;
    check_flag(underflow_o, 1'b0, "underflow cleared again");

    // Simultaneous read/write mid-range: occupancy unchanged.
    push(8'hD1); push(8'hD2);
    both(8'hD3);
    check_val(dout_o, 8'hD1, "simultaneous read data");
    check_val(count_o, 2, "simultaneous count holds");
    pop; check_val(dout_o, 8'hD2, "simultaneous second out");
    pop; check_val(dout_o, 8'hD3, "simultaneous written data out");
    check_flag(empty_o, 1'b1, "empty after simultaneous round");

    // Full fill/drain round across pointer wrap, back-to-back.
    for (i = 0; i < 8; i = i + 1) push(8'h10 + i);
    check_flag(full_o, 1'b1, "full in wrap round");
    for (i = 0; i < 8; i = i + 1) begin
      pop;
      check_val(dout_o, 8'h10 + i, "wrap round order");
    end
    check_flag(empty_o, 1'b1, "empty after wrap round");

    // Asynchronous reset discards contents; usable afterwards.
    push(8'h55); push(8'h56);
    @(negedge clk);
    rst_n = 1'b0;
    #1;
    check_val(count_o, 0, "async reset count");
    check_flag(empty_o, 1'b1, "async reset empty");
    check_flag(almost_empty_o, 1'b1, "async reset almost empty");
    check_flag(almost_full_o, 1'b0, "async reset not almost full");
    check_val(dout_o, 0, "async reset dout");
    step(1);
    @(negedge clk);
    rst_n = 1'b1;
    push(8'h77);
    pop;
    check_val(dout_o, 8'h77, "usable after async reset");

    $display("tb_sync_fifo_af done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #200000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_sync_fifo_af watchdog timeout");
    $finish;
  end
endmodule
