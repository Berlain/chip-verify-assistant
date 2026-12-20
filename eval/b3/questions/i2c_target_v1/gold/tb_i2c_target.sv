`timescale 1ns/1ps
// Self-checking TB for i2c_target. Plays an I2C master with
// open-drain SDA: master_oe pulls the bus low, otherwise the
// pull-up (or the target) decides the level.
module tb_i2c_target;
    reg clk = 1'b0;
    reg rst_n = 1'b0;
    reg scl_i = 1'b1;
    reg master_oe = 1'b0;
    wire sda_o, sda_oe;
    wire sda_bus = (master_oe || sda_oe) ? 1'b0 : 1'b1;

    i2c_target dut (
        .clk(clk), .rst_n(rst_n), .scl_i(scl_i), .sda_i(sda_bus),
        .sda_o(sda_o), .sda_oe(sda_oe)
    );

    always #5 clk = ~clk;

    integer simrun_checks = 0;
    integer simrun_errors = 0;
    integer sda_o_bad = 0;

    always @(sda_o) if (sda_o !== 1'b0) sda_o_bad = sda_o_bad + 1;

    task check;
        input cond;
        input [8*64-1:0] label;
        begin
            simrun_checks = simrun_checks + 1;
            if (cond === 1'b1) begin
                $display("ok: %0s", label);
            end else begin
                simrun_errors = simrun_errors + 1;
                $display("FAIL: %0s (scl=%b sda=%b oe=%b)", label, scl_i, sda_bus, sda_oe);
            end
        end
    endtask

    localparam H = 150;

    task start_cond;
        begin
            master_oe = 1'b0;
            scl_i = 1'b1;
            #H;
            master_oe = 1'b1;
            #H;
            scl_i = 1'b0;
            #H;
        end
    endtask

    task repeated_start;
        begin
            master_oe = 1'b0;
            #H;
            scl_i = 1'b1;
            #H;
            master_oe = 1'b1;
            #H;
            scl_i = 1'b0;
            #H;
        end
    endtask

    task stop_cond;
        begin
            master_oe = 1'b1;
            #H;
            scl_i = 1'b1;
            #H;
            master_oe = 1'b0;
            #H;
        end
    endtask

    // Send one byte, sample the ACK bit, check it against expect_ack.
    task write_byte;
        input [7:0] data;
        input expect_ack;
        input [8*64-1:0] label;
        integer b;
        reg ack_bit;
        begin
            for (b = 7; b >= 0; b = b - 1) begin
                master_oe = ~data[b];
                #H;
                scl_i = 1'b1;
                #H;
                scl_i = 1'b0;
                #H;
            end
            master_oe = 1'b0;
            #H;
            scl_i = 1'b1;
            #H;
            ack_bit = sda_bus;
            scl_i = 1'b0;
            #H;
            check(ack_bit === ~expect_ack, label);
        end
    endtask

    // Receive one byte, then drive ACK (send_ack=1) or NACK.
    task read_byte;
        input send_ack;
        input [7:0] expect_data;
        input [8*64-1:0] label;
        integer b;
        reg [7:0] data;
        begin
            data = 8'd0;
            for (b = 7; b >= 0; b = b - 1) begin
                master_oe = 1'b0;
                #H;
                scl_i = 1'b1;
                #H;
                data[b] = sda_bus;
                scl_i = 1'b0;
                #H;
            end
            master_oe = send_ack;
            #H;
            scl_i = 1'b1;
            #H;
            scl_i = 1'b0;
            #H;
            master_oe = 1'b0;
            check(data === expect_data, label);
        end
    endtask

    integer k;
    reg released_ok;

    initial begin
        #2000000;
        $display("FAIL: watchdog timeout");
        simrun_errors = simrun_errors + 1;
        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end

    initial begin
        rst_n = 1'b0;
        #100;
        check(sda_oe === 1'b0, "sda released during reset");
        check(sda_bus === 1'b1, "bus idle high during reset");
        rst_n = 1'b1;
        #100;

        // Write reg0=0xA5, reg1=0x3C (pointer auto-increment).
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "address write ack");
        write_byte(8'h00, 1'b1, "pointer byte ack");
        write_byte(8'hA6, 1'b1, "write reg0 ack");
        write_byte(8'h59, 1'b1, "write reg1 ack");
        stop_cond;

        // Read back through repeated START: ACK then NACK.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "read setup address ack");
        write_byte(8'h00, 1'b1, "read setup pointer ack");
        repeated_start;
        write_byte({7'h42, 1'b1}, 1'b1, "address read ack");
        read_byte(1'b1, 8'hA6, "read reg0 data");
        read_byte(1'b0, 8'h59, "read reg1 data after ack");
        stop_cond;

        // Pointer persists across STOP: set ptr=1, stop, read.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "pointer persist address ack");
        write_byte(8'h01, 1'b1, "pointer only write ack");
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b1}, 1'b1, "pointer persist read ack");
        read_byte(1'b0, 8'h59, "pointer persisted across stop");
        stop_cond;

        // Pointer wraps modulo 4: write reg3 then reg0.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "wrap write address ack");
        write_byte(8'h03, 1'b1, "wrap pointer ack");
        write_byte(8'h11, 1'b1, "wrap write reg3 ack");
        write_byte(8'h22, 1'b1, "wrap write reg0 ack");
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "wrap read setup ack");
        write_byte(8'h03, 1'b1, "wrap read pointer ack");
        repeated_start;
        write_byte({7'h42, 1'b1}, 1'b1, "wrap read address ack");
        read_byte(1'b1, 8'h11, "read reg3 data");
        read_byte(1'b0, 8'h22, "read wraps to reg0");
        stop_cond;

        // Pointer upper bits ignored: 0xFE selects reg2.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "upper bits address ack");
        write_byte(8'hFE, 1'b1, "upper bits pointer ack");
        write_byte(8'h76, 1'b1, "upper bits write ack");
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "upper bits read setup ack");
        write_byte(8'h02, 1'b1, "upper bits read pointer ack");
        repeated_start;
        write_byte({7'h42, 1'b1}, 1'b1, "upper bits read address ack");
        read_byte(1'b0, 8'h76, "pointer upper bits ignored");
        stop_cond;

        // Wrong address: NACK, rest ignored, nothing changes.
        // Pointer is 2 here (NACK left it unchanged).
        start_cond;
        write_byte({7'h43, 1'b0}, 1'b0, "wrong address write nack");
        write_byte(8'h00, 1'b0, "byte after wrong address ignored");
        write_byte(8'hFF, 1'b0, "second byte after wrong address ignored");
        stop_cond;
        start_cond;
        write_byte({7'h43, 1'b1}, 1'b0, "wrong address read nack");
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b1}, 1'b1, "after wrong address read ack");
        read_byte(1'b0, 8'h76, "wrong address changed nothing");
        stop_cond;

        // After master NACK the target releases SDA and ignores clocks.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "nack release setup ack");
        write_byte(8'h00, 1'b1, "nack release pointer ack");
        repeated_start;
        write_byte({7'h42, 1'b1}, 1'b1, "nack release read ack");
        read_byte(1'b0, 8'h22, "read before nack release");
        released_ok = 1'b1;
        for (k = 0; k < 9; k = k + 1) begin
            master_oe = 1'b0;
            #H;
            scl_i = 1'b1;
            #H;
            if (sda_oe !== 1'b0 || sda_bus !== 1'b1) released_ok = 1'b0;
            scl_i = 1'b0;
            #H;
        end
        check(released_ok === 1'b1, "sda released after nack");
        stop_cond;

        // Async reset in the middle of a transaction.
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "reset test address ack");
        write_byte(8'h02, 1'b1, "reset test pointer ack");
        rst_n = 1'b0;
        #1;
        check(sda_oe === 1'b0, "async reset releases sda");
        #100;
        rst_n = 1'b1;
        #100;
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b1}, 1'b1, "read after reset ack");
        read_byte(1'b0, 8'h00, "registers cleared by reset");
        stop_cond;
        start_cond;
        write_byte({7'h42, 1'b0}, 1'b1, "write after reset ack");
        write_byte(8'h02, 1'b1, "write after reset pointer ack");
        write_byte(8'h5B, 1'b1, "write after reset data ack");
        repeated_start;
        write_byte({7'h42, 1'b0}, 1'b1, "readback setup after reset ack");
        write_byte(8'h02, 1'b1, "readback pointer after reset ack");
        repeated_start;
        write_byte({7'h42, 1'b1}, 1'b1, "readback after reset ack");
        read_byte(1'b0, 8'h5B, "usable after async reset");
        stop_cond;

        check(sda_o_bad == 0, "sda_o always zero");
        check(sda_oe === 1'b0, "sda released at end");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
