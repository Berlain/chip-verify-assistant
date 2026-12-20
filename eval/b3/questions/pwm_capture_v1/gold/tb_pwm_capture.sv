// Self-checking TB for pwm_capture (spec pwm_capture_v1).
// Register accesses occupy one clock cycle each and pwm_i keeps its
// current level during them; the waveform accounting below includes
// those cycles.
`timescale 1ns/1ps
module tb_pwm_capture;
    reg clk = 0, rst_n = 0, pwm = 0;
    reg reg_valid = 0, reg_write = 0;
    reg [2:0] reg_addr = 0;
    reg [15:0] reg_wdata = 0;
    wire reg_ready, irq;
    wire [15:0] reg_rdata;
    integer simrun_checks = 0, simrun_errors = 0;

    localparam CTRL = 3'd0, STATUS = 3'd1, PERIOD = 3'd2,
               HIGH = 3'd3, LIMIT = 3'd4;

    pwm_capture dut (
        .clk(clk), .rst_n(rst_n), .pwm_i(pwm),
        .reg_valid_i(reg_valid), .reg_ready_o(reg_ready),
        .reg_write_i(reg_write), .reg_addr_i(reg_addr),
        .reg_wdata_i(reg_wdata), .reg_rdata_o(reg_rdata),
        .irq_o(irq));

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

    // Hold pwm at level for n sampled cycles.
    task run;
        input level;
        input integer n;
        integer k;
        begin
            for (k = 0; k < n; k = k + 1) begin
                @(negedge clk); pwm = level;
                @(posedge clk); #1;
            end
        end
    endtask

    task reg_wr;
        input [2:0] addr;
        input [15:0] data;
        begin
            @(negedge clk);
            reg_valid = 1; reg_write = 1; reg_addr = addr; reg_wdata = data;
            #1; chk(reg_ready === 1'b1, "reg_ready high for write");
            @(posedge clk); #1;
            reg_valid = 0; reg_write = 0;
        end
    endtask

    task reg_rd_chk;
        input [2:0] addr;
        input [15:0] exp;
        input [8*80-1:0] label;
        begin
            @(negedge clk);
            reg_valid = 1; reg_write = 0; reg_addr = addr;
            #1;
            chk(reg_ready === 1'b1, "reg_ready high for read");
            chk(reg_rdata === exp, label);
            @(posedge clk); #1;
            reg_valid = 0;
        end
    endtask

    initial begin
        // ---- reset defaults ----
        repeat (3) @(posedge clk); #1;
        chk(reg_ready === 1'b0, "reg_ready low in reset");
        chk(irq === 1'b0, "irq low in reset");
        @(negedge clk); rst_n = 1;
        reg_rd_chk(CTRL,   16'h0000, "CTRL reset value");
        reg_rd_chk(STATUS, 16'h0000, "STATUS reset value");
        reg_rd_chk(PERIOD, 16'h0000, "PERIOD reset value");
        reg_rd_chk(HIGH,   16'h0000, "HIGH reset value");
        reg_rd_chk(LIMIT,  16'hFFFF, "LIMIT reset value");
        reg_rd_chk(3'd5,   16'h0000, "unmapped address reads zero");

        // ---- config write/readback, read-only protection ----
        reg_wr(LIMIT, 16'd20);
        reg_rd_chk(LIMIT, 16'd20, "LIMIT write readback");
        reg_wr(PERIOD, 16'hFFFF);
        reg_rd_chk(PERIOD, 16'h0000, "PERIOD is read-only");
        reg_wr(STATUS, 16'hFFFF);
        reg_rd_chk(STATUS, 16'h0000, "STATUS is read-only");
        reg_wr(3'd7, 16'hFFFF);
        reg_rd_chk(3'd7, 16'h0000, "unmapped write ignored");

        // ---- enable (irq off), measure high4/low6 => period10 high4 ----
        reg_wr(CTRL, 16'h0001);
        reg_rd_chk(CTRL, 16'h0001, "CTRL enable readback");
        run(0, 3);
        run(1, 4);            // rising edge starts measurement
        run(0, 5);
        reg_rd_chk(STATUS, 16'h0004, "capturing before completion"); // 6th low cycle
        run(1, 1);            // rising: completes period 10, high 4
        chk(irq === 1'b0, "no irq while irq-enable off");
        run(1, 2);            // high cycles 2,3 of next period
        reg_rd_chk(PERIOD, 16'd10, "period measured 10");   // high cycle 4
        reg_rd_chk(HIGH,   16'd4,  "high width measured 4"); // high cycle 5
        reg_rd_chk(STATUS, 16'h0005, "done and capturing set"); // high cycle 6
        run(0, 4);
        run(1, 1);            // completes period 10, high 6
        run(1, 1);
        run(0, 2);
        reg_rd_chk(PERIOD, 16'd10, "second period measured 10"); // low cycle 3
        reg_rd_chk(HIGH,   16'd6,  "second high width measured 6"); // low cycle 4

        // ---- disable mid-capture: results/flags retained ----
        reg_wr(CTRL, 16'h0000);       // pwm low cycle; enable drops after edge
        run(0, 1);                    // capturing clears
        reg_rd_chk(STATUS, 16'h0001, "done retained, capturing cleared on disable");
        reg_rd_chk(PERIOD, 16'd10, "period retained while disabled");
        reg_rd_chk(HIGH,   16'd6,  "high retained while disabled");

        // ---- clear flags, then waveform while disabled does nothing ----
        reg_wr(CTRL, 16'h0004);       // clear bit, enable stays 0
        reg_rd_chk(STATUS, 16'h0000, "clear-flags clears done");
        reg_rd_chk(CTRL,   16'h0000, "clear bit reads as zero");
        run(1, 3); run(0, 3); run(1, 3);
        reg_rd_chk(STATUS, 16'h0000, "no capture while disabled"); // high cycle
        reg_rd_chk(PERIOD, 16'd10, "period unchanged while disabled");

        // ---- enable while pwm high: no false start ----
        reg_wr(CTRL, 16'h0003);       // enable + irq-enable, pwm high
        run(1, 2);
        reg_rd_chk(STATUS, 16'h0000, "no false start enabling while high");
        run(0, 3);
        run(1, 2);                    // rising starts; high width 2
        run(0, 3);
        run(1, 1);                    // completes period 5, high 2
        chk(irq === 1'b1, "irq asserted with irq-enable and done");
        run(1, 1);
        run(0, 2);
        reg_rd_chk(PERIOD, 16'd5, "period 5 after enable-while-high"); // low 3
        reg_rd_chk(HIGH,   16'd2, "high 2 after enable-while-high");   // low 4
        reg_rd_chk(STATUS, 16'h0005, "done+capturing after period 5"); // low 5
        run(1, 1);                    // completes period 7, high 2
        run(0, 1);

        // ---- overflow with LIMIT=8 ----
        reg_wr(CTRL, 16'h0000);       // disable
        run(0, 1);
        reg_wr(LIMIT, 16'd8);
        reg_rd_chk(LIMIT, 16'd8, "LIMIT 8 readback");
        reg_wr(CTRL, 16'h0007);       // enable + irq-enable + clear flags
        reg_rd_chk(STATUS, 16'h0000, "flags cleared before overflow test");
        run(0, 2);
        run(1, 1);                    // rising starts measurement
        run(1, 7);                    // elapsed 7, still capturing
        reg_rd_chk(STATUS, 16'h0004, "capturing before limit reached"); // elapsed 8 edge: overflow sets after read sample
        reg_rd_chk(STATUS, 16'h0002, "overflow set at limit, capturing cleared");
        chk(irq === 1'b1, "irq asserted on overflow");
        reg_rd_chk(PERIOD, 16'd7, "period retained after overflow");
        reg_rd_chk(HIGH,   16'd2, "high retained after overflow");

        // ---- fresh measurement after overflow; overflow sticky ----
        run(0, 2);
        run(1, 3);
        run(0, 2);
        run(1, 1);                    // completes period 5, high 3
        run(1, 2);                    // high total 3 of next period
        run(0, 5);                    // high3 + low5 = period 8 pending
        // Next cycle: rising edge completing period 8 == LIMIT, and a
        // simultaneous clear-flags write wins over done/overflow setting.
        @(negedge clk);
        pwm = 1; reg_valid = 1; reg_write = 1; reg_addr = CTRL;
        reg_wdata = 16'h0007;
        @(posedge clk); #1;
        reg_valid = 0; reg_write = 0;
        chk(irq === 1'b0, "clear wins over same-edge completion");
        reg_rd_chk(STATUS, 16'h0004, "done/overflow cleared, capturing continues"); // high 2
        reg_rd_chk(PERIOD, 16'd8, "period equals LIMIT completes normally"); // high 3
        reg_rd_chk(HIGH,   16'd3, "high 3 at limit completion"); // high 4
        run(0, 4);
        run(1, 1);                    // completes period 8, high 4
        chk(irq === 1'b1, "irq again after next completion");
        run(0, 1);
        reg_rd_chk(HIGH, 16'd4, "high 4 after limit period"); // low cycle

        // ---- async reset restores defaults immediately ----
        @(negedge clk); rst_n = 0; #2;
        chk(irq === 1'b0, "async reset drops irq immediately");
        chk(reg_ready === 1'b0, "async reset drops reg_ready immediately");
        repeat (2) @(posedge clk);
        @(negedge clk); rst_n = 1; pwm = 0;
        reg_rd_chk(CTRL,   16'h0000, "CTRL default after async reset");
        reg_rd_chk(STATUS, 16'h0000, "STATUS default after async reset");
        reg_rd_chk(LIMIT,  16'hFFFF, "LIMIT default after async reset");
        reg_rd_chk(PERIOD, 16'h0000, "PERIOD default after async reset");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
