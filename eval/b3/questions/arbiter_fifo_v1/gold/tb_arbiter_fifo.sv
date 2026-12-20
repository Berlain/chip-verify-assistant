// Self-checking TB for arbiter_fifo (spec arbiter_fifo_v1).
`timescale 1ns/1ps
module tb_arbiter_fifo;
    reg clk = 0, rst_n = 0;
    reg [1:0] req = 0;
    reg [7:0] data0 = 0, data1 = 0;
    reg out_ready = 0;
    wire [1:0] grant;
    wire out_valid, out_src, full, empty;
    wire [7:0] out_data;
    wire [3:0] count;
    integer simrun_checks = 0, simrun_errors = 0, i;

    arbiter_fifo dut (
        .clk(clk), .rst_n(rst_n), .req_i(req),
        .data0_i(data0), .data1_i(data1), .grant_o(grant),
        .out_valid_o(out_valid), .out_ready_i(out_ready),
        .out_data_o(out_data), .out_src_o(out_src),
        .full_o(full), .empty_o(empty), .count_o(count));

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

    task drive;
        input [1:0] r;
        input [7:0] d0;
        input [7:0] d1;
        input rdy;
        begin
            @(negedge clk);
            req = r; data0 = d0; data1 = d1; out_ready = rdy;
            #1;
        end
    endtask

    task step;
        begin
            @(posedge clk); #1;
        end
    endtask

    task grant_cycle;
        input [1:0] r;
        input [7:0] d0;
        input [7:0] d1;
        input rdy;
        input [1:0] exp_grant;
        input [8*80-1:0] label;
        begin
            drive(r, d0, d1, rdy);
            chk(grant === exp_grant, label);
            chk((grant & ~req) === 2'b00, "grant only to requester");
            step;
        end
    endtask

    task pop_cycle;
        input [7:0] exp_data;
        input exp_src;
        input [8*80-1:0] label;
        begin
            drive(2'b00, 8'h00, 8'h00, 1'b1);
            chk(out_valid === 1'b1, label);
            chk(out_data === exp_data, label);
            chk(out_src === exp_src, label);
            chk(grant === 2'b00, "no grant without request");
            step;
        end
    endtask

    initial begin
        // ---- reset: grant suppressed even with requests ----
        drive(2'b11, 8'hA0, 8'hB0, 1'b0);
        chk(grant === 2'b00, "grant zero in reset");
        chk(count === 4'd0 && empty === 1'b1 && full === 1'b0, "empty in reset");
        chk(out_valid === 1'b0 && out_src === 1'b0, "no valid/src in reset");
        @(negedge clk); rst_n = 1; req = 2'b00;

        // ---- dual requests strictly alternate, req0 first ----
        // accepted: A0(s0) B1(s1) A2(s0) B3(s1)
        grant_cycle(2'b11, 8'hA0, 8'hB0, 1'b0, 2'b01, "dual grant 0 first after reset");
        grant_cycle(2'b11, 8'hA1, 8'hB1, 1'b0, 2'b10, "dual grant alternates to 1");
        grant_cycle(2'b11, 8'hA2, 8'hB2, 1'b0, 2'b01, "dual grant alternates to 0");
        grant_cycle(2'b11, 8'hA3, 8'hB3, 1'b0, 2'b10, "dual grant alternates to 1 again");
        chk(count === 4'd4, "count 4 after 4 grants");
        chk(out_valid === 1'b1 && out_data === 8'hA0 && out_src === 1'b0,
            "head is first accepted entry");

        // ---- single requester is work-conserving, repeats ----
        // accepted: B4(s1) B5(s1) A4(s0); priority now requester 1
        grant_cycle(2'b10, 8'h00, 8'hB4, 1'b0, 2'b10, "only req1 granted");
        grant_cycle(2'b10, 8'h00, 8'hB5, 1'b0, 2'b10, "only req1 granted again");
        grant_cycle(2'b01, 8'hA4, 8'h00, 1'b0, 2'b01, "only req0 granted");
        chk(count === 4'd7, "count 7 after single grants");

        // ---- drain 3 in order with source tags ----
        pop_cycle(8'hA0, 1'b0, "drain A0 src0");
        pop_cycle(8'hB1, 1'b1, "drain B1 src1");
        pop_cycle(8'hA2, 1'b0, "drain A2 src0");
        chk(count === 4'd4, "count 4 after 3 pops");

        // ---- simultaneous pop + grant: count holds, tail order ----
        // queue: B3 B4 B5 A4, priority requester 1
        drive(2'b11, 8'hA5, 8'hB6, 1'b1);
        chk(out_data === 8'hB3 && out_src === 1'b1, "head before simultaneous cycle");
        chk(grant === 2'b10, "simultaneous grant to priority req1");
        step;
        chk(count === 4'd4, "count holds on simultaneous pop+grant");
        pop_cycle(8'hB4, 1'b1, "drain B4 after simultaneous");
        pop_cycle(8'hB5, 1'b1, "drain B5 after simultaneous");
        pop_cycle(8'hA4, 1'b0, "drain A4 after simultaneous");
        pop_cycle(8'hB6, 1'b1, "simultaneous entry at tail");
        chk(count === 4'd0 && empty === 1'b1 && out_valid === 1'b0, "empty after drain");
        chk(out_src === 1'b0, "src zero while empty");

        // ---- pop while empty is harmless ----
        drive(2'b00, 8'h00, 8'h00, 1'b1);
        chk(out_valid === 1'b0, "no valid while empty pop");
        step;
        chk(count === 4'd0 && empty === 1'b1, "empty pop keeps count zero");
        grant_cycle(2'b01, 8'hA6, 8'h00, 1'b0, 2'b01, "grant after empty pop");
        pop_cycle(8'hA6, 1'b0, "entry intact after empty pop");

        // ---- fill to full with requester 0 ----
        for (i = 0; i < 8; i = i + 1)
            grant_cycle(2'b01, 8'h10 + i[7:0], 8'h00, 1'b0, 2'b01, "fill grant");
        chk(count === 4'd8 && full === 1'b1 && empty === 1'b0, "full at depth 8");
        chk(out_data === 8'h10 && out_src === 1'b0, "head at full");

        // ---- full: arbitration pauses, requests held not dropped ----
        // priority is requester 1 (last grant was requester 0)
        grant_cycle(2'b11, 8'hA8, 8'hB8, 1'b0, 2'b00, "no grant while full");
        grant_cycle(2'b11, 8'hA8, 8'hB8, 1'b0, 2'b00, "still no grant while full");
        chk(count === 4'd8 && full === 1'b1, "count holds while full paused");
        chk(out_data === 8'h10, "head not overwritten while full");

        // ---- full + pop in same cycle: held request granted ----
        drive(2'b11, 8'hA8, 8'hB8, 1'b1);
        chk(grant === 2'b10, "held priority request granted when pop frees space");
        chk(out_data === 8'h10, "head consumed in full simultaneous cycle");
        step;
        chk(count === 4'd8 && full === 1'b1, "count stays 8 on full pop+grant");
        grant_cycle(2'b11, 8'hA9, 8'hB9, 1'b0, 2'b00, "full again after pop+grant");
        for (i = 1; i < 8; i = i + 1)
            pop_cycle(8'h10 + i[7:0], 1'b0, "drain fill order after full");
        pop_cycle(8'hB8, 1'b1, "held request entry at tail, not lost");
        chk(count === 4'd0 && empty === 1'b1, "empty after full drain");

        // ---- fairness across pointer wrap: 6 alternating grants ----
        // priority is requester 0 (last grant was requester 1)
        grant_cycle(2'b11, 8'hC0, 8'hD0, 1'b0, 2'b01, "wrap fairness grant 0");
        grant_cycle(2'b11, 8'hC1, 8'hD1, 1'b0, 2'b10, "wrap fairness grant 1");
        grant_cycle(2'b11, 8'hC2, 8'hD2, 1'b0, 2'b01, "wrap fairness grant 0 again");
        grant_cycle(2'b11, 8'hC3, 8'hD3, 1'b0, 2'b10, "wrap fairness grant 1 again");
        grant_cycle(2'b11, 8'hC4, 8'hD4, 1'b0, 2'b01, "wrap fairness grant 0 third");
        grant_cycle(2'b11, 8'hC5, 8'hD5, 1'b0, 2'b10, "wrap fairness grant 1 third");
        pop_cycle(8'hC0, 1'b0, "wrap drain C0");
        pop_cycle(8'hD1, 1'b1, "wrap drain D1");
        pop_cycle(8'hC2, 1'b0, "wrap drain C2");
        pop_cycle(8'hD3, 1'b1, "wrap drain D3");
        pop_cycle(8'hC4, 1'b0, "wrap drain C4");
        pop_cycle(8'hD5, 1'b1, "wrap drain D5");

        // ---- async reset discards entries and restores priority ----
        grant_cycle(2'b01, 8'hE0, 8'h00, 1'b0, 2'b01, "pre-reset grant 0");
        grant_cycle(2'b10, 8'h00, 8'hE1, 1'b0, 2'b10, "pre-reset grant 1");
        chk(count === 4'd2, "count 2 before async reset");
        @(negedge clk); rst_n = 0; req = 2'b11; #2;
        chk(count === 4'd0 && empty === 1'b1, "async reset clears count immediately");
        chk(grant === 2'b00 && out_valid === 1'b0, "async reset clears grant/valid");
        repeat (2) @(posedge clk);
        @(negedge clk); rst_n = 1; req = 2'b00;
        grant_cycle(2'b11, 8'hF0, 8'h60, 1'b0, 2'b01, "req0 priority after async reset");
        pop_cycle(8'hF0, 1'b0, "entry after async reset");
        chk(count === 4'd0 && empty === 1'b1, "empty at end");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
