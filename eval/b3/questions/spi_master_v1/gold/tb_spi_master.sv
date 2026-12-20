`timescale 1ns/1ps
// Self-checking TB for spi_master. Plays a mode-0 SPI slave:
// presents MISO bit 7 when CS falls, advances on SCK falling
// edges, captures MOSI on SCK rising edges.
module tb_spi_master;
    reg clk = 1'b0;
    reg rst_n = 1'b0;
    reg start_i = 1'b0;
    reg [7:0] tx_data_i = 8'd0;
    reg [3:0] div_i = 4'd0;
    reg miso_i = 1'b0;
    wire busy_o, done_o, sck_o, mosi_o, cs_n_o;
    wire [7:0] rx_data_o;

    spi_master dut (
        .clk(clk), .rst_n(rst_n), .start_i(start_i),
        .tx_data_i(tx_data_i), .div_i(div_i), .miso_i(miso_i),
        .busy_o(busy_o), .done_o(done_o), .rx_data_o(rx_data_o),
        .sck_o(sck_o), .mosi_o(mosi_o), .cs_n_o(cs_n_o)
    );

    always #5 clk = ~clk;

    integer simrun_checks = 0;
    integer simrun_errors = 0;

    task check;
        input cond;
        input [8*64-1:0] label;
        begin
            simrun_checks = simrun_checks + 1;
            if (cond === 1'b1) begin
                $display("ok: %0s", label);
            end else begin
                simrun_errors = simrun_errors + 1;
                $display("FAIL: %0s (busy=%b done=%b cs_n=%b sck=%b mosi=%b rx=%h)",
                         label, busy_o, done_o, cs_n_o, sck_o, mosi_o, rx_data_o);
            end
        end
    endtask

    // ---- slave model + bus monitors ----
    reg [7:0] slave_tx = 8'd0;
    integer slave_idx = 0;
    reg [7:0] mosi_cap = 8'd0;
    integer sck_rises = 0;
    integer sck_falls = 0;
    integer done_pulses = 0;
    integer edge_times [0:63];
    integer edge_count = 0;
    integer done_rise_t = 0;
    integer done_width = 0;

    always @(negedge cs_n_o) begin
        miso_i = slave_tx[7];
        slave_idx = 7;
        mosi_cap = 8'd0;
        sck_rises = 0;
        sck_falls = 0;
        edge_count = 0;
    end
    always @(posedge sck_o) begin
        if (!cs_n_o) begin
            mosi_cap = {mosi_cap[6:0], mosi_o};
            sck_rises = sck_rises + 1;
            edge_times[edge_count] = $time;
            edge_count = edge_count + 1;
        end
    end
    always @(negedge sck_o) begin
        if (!cs_n_o) begin
            sck_falls = sck_falls + 1;
            edge_times[edge_count] = $time;
            edge_count = edge_count + 1;
            if (slave_idx > 0) begin
                slave_idx = slave_idx - 1;
                miso_i = slave_tx[slave_idx];
            end
        end
    end
    always @(posedge done_o) begin
        done_pulses = done_pulses + 1;
        done_rise_t = $time;
    end
    always @(negedge done_o) begin
        if (done_rise_t != 0) done_width = $time - done_rise_t;
    end

    task cycle;
        begin
            @(posedge clk);
            #1;
        end
    endtask

    integer accept_t;
    integer wait_cycles;
    integer i;
    integer spacing_ok;
    integer prev_done;

    // Run one full transfer and check timing/data. disturb=1 pulses
    // start_i with different tx/div in the middle of the transfer.
    task run_transfer;
        input [7:0] tx;
        input [7:0] slave;
        input [3:0] divv;
        input disturb;
        input [8*64-1:0] tag;
        begin
            slave_tx = slave;
            tx_data_i = tx;
            div_i = divv;
            start_i = 1'b1;
            @(posedge clk);
            accept_t = $time;
            #1;
            start_i = 1'b0;
            check(busy_o === 1'b1, {tag, " busy after accept"});
            check(cs_n_o === 1'b0, {tag, " cs low after accept"});
            check(sck_o === 1'b0, {tag, " sck low after accept"});
            check(mosi_o === tx[7], {tag, " mosi msb after accept"});
            prev_done = done_pulses;
            wait_cycles = 0;
            spacing_ok = 1;
            while (done_o !== 1'b1 && wait_cycles < 600) begin
                cycle;
                wait_cycles = wait_cycles + 1;
                if (disturb && wait_cycles == 5) begin
                    tx_data_i = ~tx;
                    div_i = 4'd7;
                    start_i = 1'b1;
                end
                if (disturb && wait_cycles == 6) begin
                    start_i = 1'b0;
                    tx_data_i = tx;
                    div_i = divv;
                end
                if (done_o !== 1'b1 && busy_o !== 1'b1)
                    spacing_ok = 0;
            end
            check(spacing_ok == 1, {tag, " busy held during transfer"});
            check(done_o === 1'b1, {tag, " done asserted"});
            check(wait_cycles == 17 * (divv + 1), {tag, " transfer duration cycles"});
            check(busy_o === 1'b0, {tag, " busy low at done"});
            check(cs_n_o === 1'b1, {tag, " cs high at done"});
            check(sck_o === 1'b0, {tag, " sck low at done"});
            check(rx_data_o === slave, {tag, " rx byte"});
            check(mosi_cap === tx, {tag, " mosi byte msb first"});
            check(sck_rises == 8, {tag, " eight sck rising edges"});
            check(sck_falls == 8, {tag, " eight sck falling edges"});
            spacing_ok = 1;
            if (edge_count != 16) spacing_ok = 0;
            if (edge_count >= 1 && edge_times[0] - accept_t != (divv + 1) * 10)
                spacing_ok = 0;
            for (i = 1; i < edge_count && i < 16; i = i + 1)
                if (edge_times[i] - edge_times[i-1] != (divv + 1) * 10)
                    spacing_ok = 0;
            check(spacing_ok == 1, {tag, " sck phase spacing"});
            cycle;
            check(done_o === 1'b0, {tag, " done is one cycle pulse"});
            check(done_pulses == prev_done + 1, {tag, " exactly one done pulse"});
            check(done_width == 10, {tag, " done pulse width"});
            check(rx_data_o === slave, {tag, " rx holds after done"});
            check(mosi_o === tx[0], {tag, " mosi holds last bit"});
        end
    endtask

    initial begin
        #500000;
        $display("FAIL: watchdog timeout");
        simrun_errors = simrun_errors + 1;
        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end

    initial begin
        rst_n = 1'b0;
        repeat (3) cycle;
        check(busy_o === 1'b0, "not busy after reset");
        check(done_o === 1'b0, "done low after reset");
        check(cs_n_o === 1'b1, "cs high after reset");
        check(sck_o === 1'b0, "sck low after reset");
        check(mosi_o === 1'b0, "mosi low after reset");
        check(rx_data_o === 8'd0, "rx zero after reset");
        rst_n = 1'b1;
        cycle;
        check(busy_o === 1'b0 && cs_n_o === 1'b1, "idle after reset release");

        run_transfer(8'hA6, 8'h3C, 4'd0, 1'b0, "div0");
        run_transfer(8'h59, 8'hC3, 4'd2, 1'b0, "div2");
        run_transfer(8'h96, 8'h5A, 4'd1, 1'b1, "start while busy ignored");
        run_transfer(8'h00, 8'hFF, 4'd0, 1'b0, "back to back zeros");
        run_transfer(8'hFF, 8'h00, 4'd0, 1'b0, "back to back ones");
        run_transfer(8'h81, 8'h7E, 4'd15, 1'b0, "div15 max");

        // Async reset in the middle of a transfer.
        slave_tx = 8'hA5;
        tx_data_i = 8'h3C;
        div_i = 4'd3;
        start_i = 1'b1;
        cycle;
        start_i = 1'b0;
        repeat (10) cycle;
        check(busy_o === 1'b1 && cs_n_o === 1'b0, "mid transfer before async reset");
        prev_done = done_pulses;
        @(negedge clk);
        rst_n = 1'b0;
        #1;
        check(busy_o === 1'b0, "async reset clears busy");
        check(cs_n_o === 1'b1, "async reset raises cs");
        check(sck_o === 1'b0, "async reset clears sck");
        check(done_o === 1'b0, "async reset clears done");
        check(mosi_o === 1'b0, "async reset clears mosi");
        check(rx_data_o === 8'd0, "async reset clears rx");
        repeat (2) cycle;
        check(done_pulses == prev_done, "aborted transfer gives no done");
        rst_n = 1'b1;
        cycle;
        run_transfer(8'hC9, 8'h36, 4'd1, 1'b0, "transfer after async reset");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
