`timescale 1ns/1ps
// Self-checking TB for packet_fifo. A queue model simrun_checks count,
// valid, ready, head data and head last every cycle; directed
// phases cover full/backpressure/last, then a randomised stream
// with random ready backpressure runs against the same model.
module tb_packet_fifo;
    reg clk = 1'b0;
    reg rst_n = 1'b0;
    reg s_valid_i = 1'b0;
    wire s_ready_o;
    reg [7:0] s_data_i = 8'd0;
    reg s_last_i = 1'b0;
    wire m_valid_o;
    reg m_ready_i = 1'b0;
    wire [7:0] m_data_o;
    wire m_last_o;
    wire [3:0] count_o;

    packet_fifo dut (
        .clk(clk), .rst_n(rst_n),
        .s_valid_i(s_valid_i), .s_ready_o(s_ready_o),
        .s_data_i(s_data_i), .s_last_i(s_last_i),
        .m_valid_o(m_valid_o), .m_ready_i(m_ready_i),
        .m_data_o(m_data_o), .m_last_o(m_last_o), .count_o(count_o)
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
                $display("FAIL: %0s (count=%0d s_ready=%b m_valid=%b m_data=%h m_last=%b)",
                         label, count_o, s_ready_o, m_valid_o, m_data_o, m_last_o);
            end
        end
    endtask

    // ---- queue model ----
    reg [7:0] exp_data [0:4095];
    reg exp_last [0:4095];
    integer q_head = 0;
    integer q_tail = 0;
    reg last_push_acc = 1'b0;

    // Drive one cycle, verify outputs against the model in that
    // cycle, then advance the model across the clock edge.
    task drive_cycle;
        input sv;
        input [7:0] data;
        input last;
        input mr;
        integer model_count;
        reg exp_valid, exp_ready, pop_acc;
        reg cycle_ok;
        begin
            s_valid_i = sv;
            s_data_i = data;
            s_last_i = last;
            m_ready_i = mr;
            #1;
            model_count = q_tail - q_head;
            exp_valid = (model_count != 0);
            exp_ready = (model_count < 8) || (exp_valid && mr);
            cycle_ok = 1'b1;
            if (count_o !== model_count[3:0]) cycle_ok = 1'b0;
            if (m_valid_o !== exp_valid) cycle_ok = 1'b0;
            if (s_ready_o !== exp_ready) cycle_ok = 1'b0;
            if (exp_valid) begin
                if (m_data_o !== exp_data[q_head]) cycle_ok = 1'b0;
                if (m_last_o !== exp_last[q_head]) cycle_ok = 1'b0;
            end else begin
                if (m_data_o !== 8'd0) cycle_ok = 1'b0;
                if (m_last_o !== 1'b0) cycle_ok = 1'b0;
            end
            simrun_checks = simrun_checks + 1;
            if (!cycle_ok) begin
                simrun_errors = simrun_errors + 1;
                $display("FAIL: model cycle (count=%0d exp=%0d s_ready=%b exp=%b m_valid=%b exp=%b m_data=%h m_last=%b)",
                         count_o, model_count, s_ready_o, exp_ready,
                         m_valid_o, exp_valid, m_data_o, m_last_o);
            end
            last_push_acc = sv && s_ready_o;
            pop_acc = m_valid_o && mr;
            @(posedge clk);
            #1;
            if (pop_acc) q_head = q_head + 1;
            if (last_push_acc) begin
                exp_data[q_tail] = data;
                exp_last[q_tail] = last;
                q_tail = q_tail + 1;
            end
            if (count_o !== (q_tail - q_head)) begin
                simrun_errors = simrun_errors + 1;
                $display("FAIL: count after edge (count=%0d exp=%0d)",
                         count_o, q_tail - q_head);
            end
        end
    endtask

    integer i, r;
    reg [31:0] seed;
    reg presenting;
    reg [7:0] cur_data;
    reg cur_last;
    integer pkt_left;
    integer rand_v;

    initial begin
        #1000000;
        $display("FAIL: watchdog timeout");
        simrun_errors = simrun_errors + 1;
        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end

    initial begin
        seed = 32'h12345678;
        rst_n = 1'b0;
        repeat (3) @(posedge clk);
        #1;
        check(count_o === 4'd0, "count zero during reset");
        check(m_valid_o === 1'b0, "m_valid low during reset");
        check(s_ready_o === 1'b0, "s_ready low during reset");
        check(m_data_o === 8'd0 && m_last_o === 1'b0, "output zero during reset");
        rst_n = 1'b1;
        @(posedge clk);
        #1;
        m_ready_i = 1'b0;
        check(s_ready_o === 1'b1, "s_ready high when empty");
        check(m_valid_o === 1'b0, "m_valid low when empty");

        // Single beat: visible the cycle after acceptance.
        drive_cycle(1'b1, 8'hA5, 1'b1, 1'b0);
        check(m_valid_o === 1'b1 && m_data_o === 8'hA5 && m_last_o === 1'b1,
              "single beat visible after accept");
        check(count_o === 4'd1, "count one after single push");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(m_valid_o === 1'b0 && count_o === 4'd0, "empty after single pop");
        check(m_data_o === 8'd0 && m_last_o === 1'b0, "output zero when empty");

        // One packet of four, last only on the final beat.
        drive_cycle(1'b1, 8'h10, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h11, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h12, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h13, 1'b1, 1'b0);
        check(count_o === 4'd4, "count four after packet push");
        check(m_data_o === 8'h10 && m_last_o === 1'b0, "packet head first beat");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(m_data_o === 8'h12 && m_last_o === 1'b0, "packet third beat no last");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(m_data_o === 8'h13 && m_last_o === 1'b1, "packet last beat flagged");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(count_o === 4'd0 && m_valid_o === 1'b0, "empty after packet drain");

        // Head held stable under backpressure while pushing more.
        drive_cycle(1'b1, 8'h20, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h21, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h22, 1'b1, 1'b0);
        drive_cycle(1'b1, 8'h23, 1'b0, 1'b0);
        check(m_data_o === 8'h20 && m_last_o === 1'b0,
              "head stable under backpressure");
        drive_cycle(1'b1, 8'h24, 1'b1, 1'b0);
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b0);
        check(m_data_o === 8'h20 && count_o === 4'd5,
              "head and count held under backpressure");
        for (i = 0; i < 5; i = i + 1)
            drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(count_o === 4'd0, "drained after backpressure");

        // Fill to full: backpressure, no drop, no overwrite.
        drive_cycle(1'b1, 8'h30, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h31, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h32, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h33, 1'b1, 1'b0);
        drive_cycle(1'b1, 8'h34, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h35, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h36, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h37, 1'b1, 1'b0);
        check(count_o === 4'd8, "count eight when full");
        m_ready_i = 1'b0;
        #1;
        check(s_ready_o === 1'b0, "s_ready low when full no pop");
        drive_cycle(1'b1, 8'hEE, 1'b1, 1'b0);
        drive_cycle(1'b1, 8'hEE, 1'b1, 1'b0);
        check(count_o === 4'd8 && m_data_o === 8'h30,
              "full push attempt not accepted");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b0);
        // Simultaneous pop at full accepts a new beat, count stays 8.
        m_ready_i = 1'b1;
        #1;
        check(s_ready_o === 1'b1, "s_ready high at full with pop");
        drive_cycle(1'b1, 8'h38, 1'b0, 1'b1);
        check(count_o === 4'd8, "count stays eight on full simultaneous");
        check(m_data_o === 8'h31, "head advances on full simultaneous");
        for (i = 0; i < 8; i = i + 1)
            drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(count_o === 4'd0 && m_valid_o === 1'b0,
              "full drain order preserved rejected beat absent");

        // Pointer wraparound: three full fill/drain rounds.
        for (r = 0; r < 3; r = r + 1) begin
            for (i = 0; i < 8; i = i + 1)
                drive_cycle(1'b1, 8'h40 + r * 16 + i, (i == 3) || (i == 7), 1'b0);
            check(count_o === 4'd8, "wraparound round full");
            for (i = 0; i < 8; i = i + 1)
                drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
            check(count_o === 4'd0, "wraparound round drained");
        end

        // Randomised stream with random ready backpressure.
        presenting = 1'b0;
        cur_data = 8'h80;
        pkt_left = 1;
        for (i = 0; i < 300; i = i + 1) begin
            if (!presenting) begin
                rand_v = {$random(seed)} % 100;
                if (rand_v < 75) begin
                    presenting = 1'b1;
                    cur_last = (pkt_left == 1);
                end
            end
            rand_v = {$random(seed)} % 100;
            drive_cycle(presenting, cur_data, cur_last, rand_v < 60);
            if (presenting && last_push_acc) begin
                presenting = 1'b0;
                cur_data = cur_data + 8'd1;
                if (pkt_left == 1)
                    pkt_left = ({$random(seed)} % 6) + 1;
                else
                    pkt_left = pkt_left - 1;
            end
        end
        i = 0;
        while ((q_tail - q_head) != 0 && i < 40) begin
            drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
            i = i + 1;
        end
        check(count_o === 4'd0 && m_valid_o === 1'b0, "empty after random stream");

        // Async reset discards stored beats.
        drive_cycle(1'b1, 8'h51, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h52, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h53, 1'b1, 1'b0);
        check(count_o === 4'd3, "three beats before async reset");
        @(negedge clk);
        rst_n = 1'b0;
        s_valid_i = 1'b0;
        m_ready_i = 1'b0;
        #1;
        check(count_o === 4'd0, "async reset clears count");
        check(m_valid_o === 1'b0, "async reset clears m_valid");
        check(s_ready_o === 1'b0, "async reset clears s_ready");
        check(m_data_o === 8'd0 && m_last_o === 1'b0,
              "async reset clears output");
        q_head = 0;
        q_tail = 0;
        repeat (2) @(posedge clk);
        #1;
        rst_n = 1'b1;
        @(posedge clk);
        #1;
        drive_cycle(1'b1, 8'h61, 1'b0, 1'b0);
        drive_cycle(1'b1, 8'h62, 1'b1, 1'b0);
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(m_data_o === 8'h62 && m_last_o === 1'b1,
              "usable after async reset");
        drive_cycle(1'b0, 8'd0, 1'b0, 1'b1);
        check(count_o === 4'd0, "empty at end");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
