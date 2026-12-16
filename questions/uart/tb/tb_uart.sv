`timescale 1ns / 1ps
// tb_uart -- self-checking testbench for uart (CLKS_PER_BIT=8).
module tb_uart;
  logic clk, rst_n, tx_start_i, tx_o, tx_busy_o, tx_done_o;
  logic rx_drive, loopback, rx_i, rx_valid_o, frame_err_o;
  logic [7:0] tx_data_i, rx_data_o;
  integer simrun_checks;
  integer simrun_errors;
  integer valid_count;
  integer err_count;
  integer done_count;

  assign rx_i = loopback ? tx_o : rx_drive;

  uart #(.CLKS_PER_BIT(8)) dut (
      .clk(clk), .rst_n(rst_n), .tx_start_i(tx_start_i),
      .tx_data_i(tx_data_i), .tx_o(tx_o), .tx_busy_o(tx_busy_o),
      .tx_done_o(tx_done_o), .rx_i(rx_i), .rx_data_o(rx_data_o),
      .rx_valid_o(rx_valid_o), .frame_err_o(frame_err_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  // Sample pulses on negedge: they are asserted by nonblocking
  // assignments on posedge, and posedge sampling races across tools.
  always @(negedge clk) begin
    if (rx_valid_o) begin
      valid_count = valid_count + 1;
    end
    if (frame_err_o) err_count = err_count + 1;
    if (tx_done_o) done_count = done_count + 1;
  end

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

  // Send one byte in loopback; returns cycles from start pulse to the
  // cycle tx_done_o is observed.
  task automatic send_loopback(input logic [7:0] value,
                               output integer cycles);
    integer guard;
    integer done_before;
    begin
      done_before = done_count;
      @(negedge clk);
      tx_data_i = value;
      tx_start_i = 1'b1;
      @(posedge clk);
      #1;
      tx_start_i = 1'b0;
      cycles = 0;
      guard = 0;
      while (done_count == done_before && guard < 300) begin
        @(posedge clk);
        #1;
        cycles = cycles + 1;
        guard = guard + 1;
      end
      check({7'b0, (guard < 300)}, 8'd1, "tx_done arrives");
    end
  endtask

  // Drive one RX frame directly, one bit per 8 cycles, changing on
  // negedge so posedge sampling is unambiguous.
  task automatic drive_frame(input logic [7:0] value,
                             input logic stop_bit);
    integer b;
    begin
      @(negedge clk); rx_drive = 1'b0;
      repeat (8) @(posedge clk);
      for (b = 0; b < 8; b = b + 1) begin
        @(negedge clk); rx_drive = value[b];
        repeat (8) @(posedge clk);
      end
      @(negedge clk); rx_drive = stop_bit;
      repeat (8) @(posedge clk);
      @(negedge clk); rx_drive = 1'b1;
      repeat (4) @(posedge clk);
      #1;
    end
  endtask

  integer cycles;
  integer valid_before;
  integer err_before;

  initial begin
    simrun_checks = 0;
    simrun_errors = 0;
    valid_count = 0;
    err_count = 0;
    done_count = 0;
    rst_n = 1'b0; tx_start_i = 1'b0; tx_data_i = 8'h00;
    rx_drive = 1'b1; loopback = 1'b1;
    repeat (2) @(posedge clk);
    #1;
    check({7'b0, tx_o}, 8'd1, "tx idle high");
    check({7'b0, tx_busy_o}, 8'd0, "tx not busy after reset");
    rst_n = 1'b1;

    // Loopback bytes (non-palindromic so bit order matters) and the
    // exact frame duration: 10 bits x 8 cycles.
    send_loopback(8'h96, cycles);
    check(rx_data_o, 8'h96, "loopback first byte");
    // 10 bits x 8 cycles, plus one cycle for the done pulse to be
    // observed by the counter process.
    check(cycles[7:0], 8'd81, "frame duration cycles");
    check({7'b0, tx_busy_o}, 8'd0, "tx idle after done");
    send_loopback(8'h35, cycles);
    check(rx_data_o, 8'h35, "loopback second byte");
    check(valid_count[7:0], 8'd2, "two valid pulses");
    check(err_count[7:0], 8'd0, "no frame errors in loopback");

    // Direct RX stimulus.
    loopback = 1'b0;
    drive_frame(8'h5A, 1'b1);
    check(rx_data_o, 8'h5A, "direct rx byte");
    check(valid_count[7:0], 8'd3, "direct rx valid pulse");

    // Stop bit low: frame error, no valid, data unchanged.
    valid_before = valid_count;
    err_before = err_count;
    drive_frame(8'hC3, 1'b0);
    check(err_count[7:0], err_before[7:0] + 8'd1, "frame error pulse");
    check(valid_count[7:0], valid_before[7:0], "no valid on frame error");
    check(rx_data_o, 8'h5A, "rx data unchanged on frame error");

    // Short low glitch: rejected, no pulses at all.
    valid_before = valid_count;
    err_before = err_count;
    @(negedge clk); rx_drive = 1'b0;
    repeat (2) @(posedge clk);
    @(negedge clk); rx_drive = 1'b1;
    repeat (100) @(posedge clk);
    #1;
    check(valid_count[7:0], valid_before[7:0], "glitch gives no valid");
    check(err_count[7:0], err_before[7:0], "glitch gives no error");

    $display("tb_uart done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #500000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_uart watchdog timeout");
    $finish;
  end
endmodule
