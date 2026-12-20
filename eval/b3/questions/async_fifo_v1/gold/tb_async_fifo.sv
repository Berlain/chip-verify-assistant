// Self-checking TB for async_fifo (spec async_fifo_v1).
// Dual asynchronous clocks (wr 10 ns, rd 14 ns). Only behavior-zone
// properties are asserted: data order/integrity, no false-empty read,
// no false-full write loss, and flag lag within the specified bounds.
// Exact flag deassertion cycles are not asserted.
`timescale 1ns/1ps
module tb_async_fifo;
    reg wr_clk = 0, rd_clk = 0;
    reg wr_rst_n = 0, rd_rst_n = 0;
    reg wr_en = 0, rd_en = 0;
    reg [7:0] wr_data = 0;
    wire wr_full, rd_empty;
    wire [7:0] rd_data;
    integer simrun_checks = 0, simrun_errors = 0, i, lag;

    async_fifo dut (
        .wr_clk(wr_clk), .wr_rst_n(wr_rst_n),
        .wr_en_i(wr_en), .wr_data_i(wr_data), .wr_full_o(wr_full),
        .rd_clk(rd_clk), .rd_rst_n(rd_rst_n),
        .rd_en_i(rd_en), .rd_data_o(rd_data), .rd_empty_o(rd_empty));

    always #5 wr_clk = ~wr_clk;
    always #7 rd_clk = ~rd_clk;

    initial begin
        #1000000;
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

    // One wr_clk cycle with wr_en high (accepted iff not full).
    task wr_cycle;
        input [7:0] data;
        begin
            @(negedge wr_clk); wr_en = 1; wr_data = data;
            @(posedge wr_clk); #1;
            wr_en = 0;
        end
    endtask

    // Wait until rd_empty_o deasserts; returns rd edges waited in lag.
    task wait_not_empty;
        begin
            lag = 0;
            while (rd_empty === 1'b1 && lag < 20) begin
                @(posedge rd_clk); #1;
                lag = lag + 1;
            end
        end
    endtask

    // Read one byte, checking the fall-through head before the pop edge.
    task rd_cycle_chk;
        input [7:0] exp;
        input [8*80-1:0] label;
        begin
            wait_not_empty;
            chk(rd_empty === 1'b0, "data becomes available (not false-empty)");
            @(negedge rd_clk);
            chk(rd_data === exp, label);
            rd_en = 1;
            @(posedge rd_clk); #1;
            rd_en = 0;
        end
    endtask

    initial begin
        // ---- reset ----
        repeat (4) @(posedge wr_clk);
        #1;
        chk(wr_full === 1'b0, "not full in reset");
        chk(rd_empty === 1'b1, "empty in reset");
        @(negedge wr_clk); wr_rst_n = 1;
        @(negedge rd_clk); rd_rst_n = 1;
        repeat (2) @(posedge rd_clk); #1;
        chk(rd_empty === 1'b1, "empty after reset release");
        chk(wr_full === 1'b0, "not full after reset release");

        // ---- single byte: empty deasserts within bound ----
        wr_cycle(8'h5A);
        wait_not_empty;
        chk(rd_empty === 1'b0, "empty deasserts after write");
        chk(lag <= 3, "empty deassertion lag within 3 rd edges");
        rd_cycle_chk(8'h5A, "single byte read back");
        chk(rd_empty === 1'b1, "empty asserts after draining last byte");

        // ---- read attempt while empty is harmless ----
        @(negedge rd_clk); rd_en = 1;
        @(posedge rd_clk); #1; rd_en = 0;
        chk(rd_empty === 1'b1, "still empty after empty read attempt");
        wr_cycle(8'hA5);
        rd_cycle_chk(8'hA5, "data intact after empty read attempt");
        chk(rd_empty === 1'b1, "empty again after read");

        // ---- fill to full, extra write rejected, drain in order ----
        for (i = 0; i < 8; i = i + 1) wr_cycle(8'h10 + i[7:0]);
        chk(wr_full === 1'b1, "full after 8 writes");
        wr_cycle(8'hEE);   // attempted while full: must be rejected
        chk(wr_full === 1'b1, "still full after rejected write");
        for (i = 0; i < 8; i = i + 1)
            rd_cycle_chk(8'h10 + i[7:0], "fill drain order, rejected byte absent");
        chk(rd_empty === 1'b1, "empty after fill drain");

        // ---- full deasserts within bound after one read ----
        for (i = 0; i < 8; i = i + 1) wr_cycle(8'h40 + i[7:0]);
        chk(wr_full === 1'b1, "full again after refill");
        rd_cycle_chk(8'h40, "pop one from full");
        lag = 0;
        while (wr_full === 1'b1 && lag < 20) begin
            @(posedge wr_clk); #1;
            lag = lag + 1;
        end
        chk(wr_full === 1'b0, "full deasserts after read");
        chk(lag <= 3, "full deassertion lag within 3 wr edges");
        wr_cycle(8'h48);   // tail entry into freed slot
        for (i = 1; i < 8; i = i + 1)
            rd_cycle_chk(8'h40 + i[7:0], "refill drain order");
        rd_cycle_chk(8'h48, "tail byte after full deassert");
        chk(rd_empty === 1'b1, "empty after refill drain");

        // ---- sustained concurrent stream, 32 bytes, pointer wrap ----
        fork
            begin : writer
                integer k, w, aborted;
                aborted = 0;
                for (k = 0; k < 32; k = k + 1) begin
                    if (!aborted) begin
                        @(negedge wr_clk);
                        w = 0;
                        while (wr_full === 1'b1 && w < 200) begin
                            @(negedge wr_clk); w = w + 1;
                        end
                        if (wr_full === 1'b1) begin
                            aborted = 1;  // DUT wedged; fail via reader simrun_checks
                        end else begin
                            wr_en = 1; wr_data = 8'h80 + k[7:0];
                            @(posedge wr_clk); #1;
                            wr_en = 0;
                        end
                    end
                end
            end
            begin : reader
                integer k, w, aborted;
                aborted = 0;
                for (k = 0; k < 32; k = k + 1) begin
                    if (!aborted) begin
                        @(negedge rd_clk);
                        w = 0;
                        while (rd_empty === 1'b1 && w < 200) begin
                            @(negedge rd_clk); w = w + 1;
                        end
                        if (rd_empty === 1'b1) begin
                            aborted = 1;
                            chk(1'b0, "concurrent stream data available");
                        end else begin
                            chk(rd_data === (8'h80 + k[7:0]),
                                "concurrent stream order and integrity");
                            rd_en = 1;
                            @(posedge rd_clk); #1;
                            rd_en = 0;
                        end
                    end
                end
            end
        join
        chk(rd_empty === 1'b1, "empty after concurrent stream");

        // ---- async reset of both domains discards data ----
        wr_cycle(8'h01); wr_cycle(8'h02); wr_cycle(8'h03);
        wait_not_empty;
        chk(rd_empty === 1'b0, "data present before async reset");
        #3; wr_rst_n = 0; rd_rst_n = 0; #2;
        chk(wr_full === 1'b0, "async reset clears full immediately");
        chk(rd_empty === 1'b1, "async reset sets empty immediately");
        repeat (3) @(posedge wr_clk);
        @(negedge wr_clk); wr_rst_n = 1;
        @(negedge rd_clk); rd_rst_n = 1;
        wr_cycle(8'h99);
        rd_cycle_chk(8'h99, "usable after async reset");
        chk(rd_empty === 1'b1, "empty at end");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
