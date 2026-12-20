// Self-checking TB for crc_packet_parser (spec crc_packet_parser_v1).
`timescale 1ns/1ps
module tb_crc_packet_parser;
    reg clk = 0, rst_n = 0;
    reg in_valid = 0, out_ready = 0;
    reg [7:0] in_data = 0;
    wire in_ready, out_valid, out_last, pkt_ok, pkt_err;
    wire [7:0] out_data, err_count, drop_count;
    integer simrun_checks = 0, simrun_errors = 0, i;
    reg [7:0] payload [0:15];

    crc_packet_parser dut (
        .clk(clk), .rst_n(rst_n),
        .in_valid_i(in_valid), .in_ready_o(in_ready), .in_data_i(in_data),
        .out_valid_o(out_valid), .out_ready_i(out_ready),
        .out_data_o(out_data), .out_last_o(out_last),
        .pkt_ok_o(pkt_ok), .pkt_err_o(pkt_err),
        .err_count_o(err_count), .drop_count_o(drop_count));

    always #5 clk = ~clk;

    initial begin
        #500000;
        $display("TIMEOUT checks=%0d errors=%0d", simrun_checks, simrun_errors + 1);
        $finish;
    end

    task chk;
        input cond;
        input [8*80-1:0] label;
        begin
            simrun_checks = simrun_checks + 1;
            if (cond !== 1'b1) begin
                simrun_errors = simrun_errors + 1;
                $display("FAIL: %0s (t=%0t)", label, $time);
            end
        end
    endtask

    function [7:0] crc8_next;
        input [7:0] crc_in;
        input [7:0] data_in;
        reg [7:0] c;
        integer k;
        begin
            c = crc_in ^ data_in;
            for (k = 0; k < 8; k = k + 1)
                c = c[7] ? ((c << 1) ^ 8'h07) : (c << 1);
            crc8_next = c;
        end
    endfunction

    // CRC over length byte + payload[0..n-1]
    function [7:0] frame_crc;
        input integer n;
        reg [7:0] c;
        integer k;
        begin
            c = crc8_next(8'h00, n[7:0]);
            for (k = 0; k < n; k = k + 1)
                c = crc8_next(c, payload[k]);
            frame_crc = c;
        end
    endfunction

    // Present one byte for exactly one accepted cycle (ready assumed high).
    task send_byte;
        input [7:0] b;
        begin
            @(negedge clk); in_valid = 1; in_data = b;
            @(posedge clk); #1;
            @(negedge clk); in_valid = 0; in_data = 8'h00;
        end
    endtask

    task send_frame;
        input integer n;
        input corrupt;
        integer k;
        begin
            send_byte(8'hA5);
            send_byte(n[7:0]);
            for (k = 0; k < n; k = k + 1) send_byte(payload[k]);
            send_byte(frame_crc(n) ^ (corrupt ? 8'hFF : 8'h00));
        end
    endtask

    // Consume one output byte, checking data/last before the edge.
    task recv_byte;
        input [7:0] exp_data;
        input exp_last;
        input [8*80-1:0] label;
        begin
            chk(out_valid === 1'b1, label);
            chk(out_data === exp_data, label);
            chk(out_last === exp_last, label);
            @(negedge clk); out_ready = 1;
            @(posedge clk); #1;
            @(negedge clk); out_ready = 0;
        end
    endtask

    initial begin
        // ---- reset ----
        repeat (3) @(posedge clk);
        #1;
        chk(in_ready === 1'b1, "ready high in reset");
        chk(out_valid === 1'b0, "out_valid low in reset");
        chk(err_count === 8'd0 && drop_count === 8'd0, "counters zero in reset");
        chk(pkt_ok === 1'b0 && pkt_err === 1'b0, "pulses low in reset");
        @(negedge clk); rst_n = 1;

        // ---- garbage hunt, then good 3-byte packet ----
        send_byte(8'h00);
        send_byte(8'h5A);
        send_byte(8'h11);
        chk(out_valid === 1'b0, "no output from garbage");
        chk(err_count === 8'd0 && drop_count === 8'd0, "garbage not counted");
        payload[0] = 8'h01; payload[1] = 8'h02; payload[2] = 8'h03;
        send_frame(3, 0);
        chk(pkt_ok === 1'b1, "pkt_ok pulse after good CRC");
        chk(pkt_err === 1'b0, "no pkt_err on good CRC");
        chk(out_valid === 1'b1 && out_data === 8'h01, "first byte presented");
        chk(out_last === 1'b0, "last low on first of 3");
        chk(in_ready === 1'b0, "in_ready low during output");
        // stall two cycles: data stable, pkt_ok drops after one cycle
        repeat (2) @(posedge clk); #1;
        chk(pkt_ok === 1'b0, "pkt_ok is one cycle");
        chk(out_valid === 1'b1 && out_data === 8'h01, "output stable while stalled");
        recv_byte(8'h01, 1'b0, "payload byte0");
        recv_byte(8'h02, 1'b0, "payload byte1");
        recv_byte(8'h03, 1'b1, "payload byte2 last");
        chk(out_valid === 1'b0 && out_last === 1'b0, "output done after last");
        chk(in_ready === 1'b1, "in_ready back after output");

        // ---- CRC error: dropped, counted, no output ----
        payload[0] = 8'hDE; payload[1] = 8'hAD;
        send_frame(2, 1);
        chk(pkt_err === 1'b1, "pkt_err pulse on CRC mismatch");
        chk(pkt_ok === 1'b0, "no pkt_ok on CRC mismatch");
        chk(err_count === 8'd1, "err_count increments on CRC mismatch");
        chk(out_valid === 1'b0, "no output on CRC mismatch");
        chk(in_ready === 1'b1, "in_ready stays high after CRC error");
        repeat (2) @(posedge clk); #1;
        chk(pkt_err === 1'b0, "pkt_err is one cycle");
        chk(out_valid === 1'b0, "still no output after CRC error");

        // ---- oversize length 17: dropped at length, counted ----
        send_byte(8'hA5);
        send_byte(8'd17);
        chk(drop_count === 8'd1, "drop_count increments on oversize length");
        chk(pkt_err === 1'b0 && pkt_ok === 1'b0, "no pulse on oversize drop");
        for (i = 0; i < 17; i = i + 1) send_byte(8'h10 + i[7:0]);
        send_byte(8'h00);
        chk(out_valid === 1'b0, "no output from oversize frame");
        chk(err_count === 8'd1, "oversize does not count as CRC error");

        // ---- zero length: dropped, counted ----
        send_byte(8'hA5);
        send_byte(8'd0);
        chk(drop_count === 8'd2, "drop_count increments on zero length");
        chk(out_valid === 1'b0, "no output from zero-length frame");

        // ---- length byte equal to sync value is consumed as length ----
        send_byte(8'hA5);
        send_byte(8'hA5);   // 165 > 16: invalid length, not a new sync
        chk(drop_count === 8'd3, "sync-valued length byte consumed as length");

        // ---- single-byte packet, payload 0xFF, immediate accept ----
        payload[0] = 8'hFF;
        send_frame(1, 0);
        chk(pkt_ok === 1'b1, "pkt_ok for 1-byte packet");
        recv_byte(8'hFF, 1'b1, "single payload byte is last");
        chk(out_valid === 1'b0, "output done after 1-byte packet");

        // ---- max-length 16-byte packet, sync bytes inside payload ----
        for (i = 0; i < 16; i = i + 1) payload[i] = 8'hA5 ^ i[7:0];
        payload[5] = 8'hA5;
        send_frame(16, 0);
        chk(pkt_ok === 1'b1, "pkt_ok for max-length packet");
        for (i = 0; i < 16; i = i + 1)
            recv_byte(payload[i], (i == 15), "max-length payload order");
        chk(out_valid === 1'b0, "output done after max-length packet");
        chk(err_count === 8'd1 && drop_count === 8'd3, "counters unchanged by good packets");

        // ---- back-to-back good packets ----
        payload[0] = 8'h42;
        send_frame(1, 0);
        recv_byte(8'h42, 1'b1, "back-to-back first packet");
        payload[0] = 8'h43; payload[1] = 8'h44;
        send_frame(2, 0);
        recv_byte(8'h43, 1'b0, "back-to-back second packet byte0");
        recv_byte(8'h44, 1'b1, "back-to-back second packet byte1");

        // ---- async reset mid-output abandons packet and counters ----
        payload[0] = 8'h77; payload[1] = 8'h78;
        send_frame(2, 0);
        chk(out_valid === 1'b1, "output pending before async reset");
        @(negedge clk); rst_n = 0; #2;
        chk(out_valid === 1'b0, "async reset drops output immediately");
        chk(in_ready === 1'b1, "async reset restores ready immediately");
        chk(err_count === 8'd0 && drop_count === 8'd0, "async reset clears counters");
        repeat (2) @(posedge clk);
        @(negedge clk); rst_n = 1;
        payload[0] = 8'h99;
        send_frame(1, 0);
        chk(pkt_ok === 1'b1, "parser works after async reset");
        recv_byte(8'h99, 1'b1, "payload after async reset");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
