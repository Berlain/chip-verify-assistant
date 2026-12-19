`timescale 1ns / 1ps
// tb_uart_parity -- gold self-checking TB for uart_parity_v1
// (CLKS_PER_BIT=8, 8E1). Loopback plus direct-drive RX and
// cycle-sampled TX waveform checks, so TX parity generation and
// RX parity checking are verified independently.
module tb_uart_parity;
  localparam int CPB = 8;
  logic clk, rst_n, tx_start_i, tx_o, tx_busy_o, tx_done_o;
  logic [7:0] tx_data_i, rx_data_o;
  logic rx_manual, loopback, rx_i;
  logic rx_valid_o, parity_err_o, frame_err_o;
  integer simrun_checks;
  integer simrun_errors;
  integer valid_pulses, parity_pulses, frame_pulses, done_pulses;
  integer snap_valid, snap_parity, snap_frame, snap_done;
  integer i;

  assign rx_i = loopback ? tx_o : rx_manual;

  uart_parity dut (
      .clk(clk), .rst_n(rst_n), .tx_start_i(tx_start_i),
      .tx_data_i(tx_data_i), .tx_o(tx_o), .tx_busy_o(tx_busy_o),
      .tx_done_o(tx_done_o), .rx_i(rx_i), .rx_data_o(rx_data_o),
      .rx_valid_o(rx_valid_o), .parity_err_o(parity_err_o),
      .frame_err_o(frame_err_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  always @(posedge clk) begin
    if (rx_valid_o === 1'b1) valid_pulses = valid_pulses + 1;
    if (parity_err_o === 1'b1) parity_pulses = parity_pulses + 1;
    if (frame_err_o === 1'b1) frame_pulses = frame_pulses + 1;
    if (tx_done_o === 1'b1) done_pulses = done_pulses + 1;
  end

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

  task automatic snapshot;
    begin
      snap_valid = valid_pulses; snap_parity = parity_pulses;
      snap_frame = frame_pulses; snap_done = done_pulses;
    end
  endtask

  // Start a TX frame and wait for completion plus a few idle cycles.
  task automatic tx_send(input integer value);
    begin
      tx_data_i = value[7:0];
      tx_start_i = 1'b1;
      step(1);
      tx_start_i = 1'b0;
      step(11 * CPB + 4);
    end
  endtask

  // Drive one direct RX frame: start, data LSB first, parity, stop.
  task automatic rx_send(input integer value, input logic parity_bit,
                         input logic stop_bit);
    integer b;
    begin
      rx_manual = 1'b0;
      step(CPB);
      for (b = 0; b < 8; b = b + 1) begin
        rx_manual = value[b];
        step(CPB);
      end
      rx_manual = parity_bit;
      step(CPB);
      rx_manual = stop_bit;
      step(CPB);
      rx_manual = 1'b1;
      step(4);
    end
  endtask

  initial begin
    simrun_checks = 0; simrun_errors = 0;
    valid_pulses = 0; parity_pulses = 0; frame_pulses = 0; done_pulses = 0;
    rst_n = 1'b0; tx_start_i = 1'b0; tx_data_i = '0;
    rx_manual = 1'b1; loopback = 1'b1;
    step(2);
    check_flag(tx_o, 1'b1, "tx idle high after reset");
    check_flag(tx_busy_o, 1'b0, "tx not busy after reset");
    check_flag(tx_done_o, 1'b0, "tx done low after reset");
    check_val(rx_data_o, 0, "rx data zero after reset");
    check_flag(rx_valid_o, 1'b0, "rx valid low after reset");
    check_flag(parity_err_o, 1'b0, "parity err low after reset");
    check_flag(frame_err_o, 1'b0, "frame err low after reset");
    rst_n = 1'b1;
    step(2);

    // Loopback, odd popcount byte (parity bit 1) then even (parity 0).
    snapshot;
    tx_send(8'h01);
    check_val(rx_data_o, 8'h01, "loopback odd popcount byte");
    check_val(valid_pulses - snap_valid, 1, "one valid pulse odd byte");
    check_val(parity_pulses - snap_parity, 0, "no parity error odd byte");
    check_val(done_pulses - snap_done, 1, "one done pulse odd byte");
    check_flag(tx_busy_o, 1'b0, "tx idle after frame");
    check_flag(tx_o, 1'b1, "tx back to idle high");
    snapshot;
    tx_send(8'h96);
    check_val(rx_data_o, 8'h96, "loopback even popcount byte");
    check_val(valid_pulses - snap_valid, 1, "one valid pulse even byte");
    check_val(parity_pulses - snap_parity, 0, "no parity error even byte");

    // TX waveform sampled bit by bit: 0x03 has even parity bit 0,
    // which distinguishes parity from the stop bit and from odd parity.
    loopback = 1'b0;
    snapshot;
    tx_data_i = 8'h03;
    tx_start_i = 1'b1;
    step(1);
    tx_start_i = 1'b0;
    check_flag(tx_busy_o, 1'b1, "busy right after accept");
    check_flag(tx_o, 1'b0, "start bit right after accept");
    for (i = 0; i < 8; i = i + 1) begin
      step(CPB);
      check_flag(tx_o, (8'h03 >> i) & 1, "tx data bit lsb first");
    end
    step(CPB);
    check_flag(tx_o, 1'b0, "tx even parity bit low for 0x03");
    check_flag(tx_done_o, 1'b0, "no done before stop bit");
    step(CPB);
    check_flag(tx_o, 1'b1, "tx stop bit high");
    check_flag(tx_busy_o, 1'b1, "busy during stop bit");
    step(CPB);
    check_flag(tx_done_o, 1'b1, "done pulse at frame end");
    check_flag(tx_busy_o, 1'b0, "busy drops at frame end");
    step(1);
    check_flag(tx_done_o, 1'b0, "done pulse lasts one cycle");
    check_val(done_pulses - snap_done, 1, "waveform frame one done");

    // TX parity bit high for odd popcount 0x01 (waveform).
    tx_data_i = 8'h01;
    tx_start_i = 1'b1;
    step(1);
    tx_start_i = 1'b0;
    step(9 * CPB);
    check_flag(tx_o, 1'b1, "tx even parity bit high for 0x01");
    step(2 * CPB + 2);
    check_flag(tx_busy_o, 1'b0, "tx idle after parity waveform frame");

    // Busy start ignored: perturb mid-frame, original byte arrives,
    // exactly one done and one valid pulse.
    loopback = 1'b1;
    snapshot;
    tx_data_i = 8'h5A;
    tx_start_i = 1'b1;
    step(1);
    tx_start_i = 1'b0;
    step(20);
    tx_data_i = 8'hA5;
    tx_start_i = 1'b1;
    step(1);
    tx_start_i = 1'b0;
    step(11 * CPB + 10);
    check_val(rx_data_o, 8'h5A, "busy start ignored byte");
    check_val(done_pulses - snap_done, 1, "busy start ignored done count");
    check_val(valid_pulses - snap_valid, 1, "busy start ignored valid count");
    check_val(parity_pulses - snap_parity, 0, "busy start no parity error");

    // Direct RX, correct parity (0x5A even popcount, parity 0).
    loopback = 1'b0;
    snapshot;
    rx_send(8'h5A, 1'b0, 1'b1);
    check_val(rx_data_o, 8'h5A, "direct rx byte");
    check_val(valid_pulses - snap_valid, 1, "direct rx valid pulse");
    check_val(parity_pulses - snap_parity, 0, "direct rx no parity error");
    check_flag(rx_valid_o, 1'b0, "valid pulse ended after frame");

    // Direct RX, wrong parity: parity_err pulse, no valid, data holds.
    snapshot;
    rx_send(8'hA5, 1'b1, 1'b1);
    check_val(parity_pulses - snap_parity, 1, "parity error pulse");
    check_val(valid_pulses - snap_valid, 0, "no valid on parity error");
    check_val(frame_pulses - snap_frame, 0, "no frame error on parity error");
    check_val(rx_data_o, 8'h5A, "rx data unchanged on parity error");
    check_flag(parity_err_o, 1'b0, "parity pulse ended after frame");

    // Direct RX, correct parity but stop low: frame_err only.
    snapshot;
    rx_send(8'h3C, 1'b0, 1'b0);
    check_val(frame_pulses - snap_frame, 1, "frame error pulse");
    check_val(parity_pulses - snap_parity, 0, "no parity error on frame error");
    check_val(valid_pulses - snap_valid, 0, "no valid on frame error");
    check_val(rx_data_o, 8'h5A, "rx data unchanged on frame error");
    step(8);

    // Both wrong: parity and frame errors pulse together, no valid.
    snapshot;
    rx_send(8'h01, 1'b0, 1'b0);
    check_val(parity_pulses - snap_parity, 1, "both errors parity pulse");
    check_val(frame_pulses - snap_frame, 1, "both errors frame pulse");
    check_val(valid_pulses - snap_valid, 0, "no valid on both errors");
    check_val(rx_data_o, 8'h5A, "rx data unchanged on both errors");
    step(8);

    // Short low glitch rejected: no pulses, data holds.
    snapshot;
    rx_manual = 1'b0;
    step(2);
    rx_manual = 1'b1;
    step(11 * CPB + 8);
    check_val(valid_pulses - snap_valid, 0, "glitch gives no valid");
    check_val(parity_pulses - snap_parity, 0, "glitch gives no parity error");
    check_val(frame_pulses - snap_frame, 0, "glitch gives no frame error");
    check_val(rx_data_o, 8'h5A, "rx data holds after glitch");

    // Back-to-back direct frames (stop bit then immediate start).
    snapshot;
    rx_send(8'h11, 1'b0, 1'b1);
    check_val(rx_data_o, 8'h11, "back to back first byte");
    rx_send(8'h22, 1'b0, 1'b1);
    check_val(rx_data_o, 8'h22, "back to back second byte");
    check_val(valid_pulses - snap_valid, 2, "back to back two valid pulses");
    check_val(parity_pulses - snap_parity, 0, "back to back no parity error");

    // Asynchronous reset mid-frame abandons it; loopback works after.
    loopback = 1'b1;
    tx_data_i = 8'h77;
    tx_start_i = 1'b1;
    step(1);
    tx_start_i = 1'b0;
    step(20);
    @(negedge clk);
    rst_n = 1'b0;
    #1;
    check_flag(tx_o, 1'b1, "async reset tx idle");
    check_flag(tx_busy_o, 1'b0, "async reset busy low");
    check_val(rx_data_o, 0, "async reset rx data");
    check_flag(parity_err_o, 1'b0, "async reset parity err low");
    step(1);
    @(negedge clk);
    rst_n = 1'b1;
    step(2);
    snapshot;
    tx_send(8'h81);
    check_val(rx_data_o, 8'h81, "loopback after async reset");
    check_val(valid_pulses - snap_valid, 1, "valid after async reset");
    check_val(parity_pulses - snap_parity, 0, "no parity error after reset");

    $display("tb_uart_parity done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #500000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_uart_parity watchdog timeout");
    $finish;
  end
endmodule
