`timescale 1ns/1ps
// Self-checking TB for axil_reg_slave. Plays an AXI4-Lite master:
// AW/W in either order, response backpressure, bounded waits so a
// broken slave fails simrun_checks instead of hanging the TB.
module tb_axil_reg_slave;
    reg clk = 1'b0;
    reg rst_n = 1'b0;
    reg [7:0] awaddr_i = 8'd0;
    reg awvalid_i = 1'b0;
    wire awready_o;
    reg [31:0] wdata_i = 32'd0;
    reg [3:0] wstrb_i = 4'd0;
    reg wvalid_i = 1'b0;
    wire wready_o;
    wire [1:0] bresp_o;
    wire bvalid_o;
    reg bready_i = 1'b0;
    reg [7:0] araddr_i = 8'd0;
    reg arvalid_i = 1'b0;
    wire arready_o;
    wire [31:0] rdata_o;
    wire [1:0] rresp_o;
    wire rvalid_o;
    reg rready_i = 1'b0;

    axil_reg_slave dut (
        .clk(clk), .rst_n(rst_n),
        .awaddr_i(awaddr_i), .awvalid_i(awvalid_i), .awready_o(awready_o),
        .wdata_i(wdata_i), .wstrb_i(wstrb_i), .wvalid_i(wvalid_i),
        .wready_o(wready_o), .bresp_o(bresp_o), .bvalid_o(bvalid_o),
        .bready_i(bready_i), .araddr_i(araddr_i), .arvalid_i(arvalid_i),
        .arready_o(arready_o), .rdata_o(rdata_o), .rresp_o(rresp_o),
        .rvalid_o(rvalid_o), .rready_i(rready_i)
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
                $display("FAIL: %0s (awr=%b wr=%b bv=%b bresp=%b arr=%b rv=%b rdata=%h rresp=%b)",
                         label, awready_o, wready_o, bvalid_o, bresp_o,
                         arready_o, rvalid_o, rdata_o, rresp_o);
            end
        end
    endtask

    task cycle;
        begin
            @(posedge clk);
            #1;
        end
    endtask

    // order: 0 = AW+W same cycle, 1 = AW first, 2 = W first.
    // bdelay: cycles to hold bready low after bvalid, checking hold.
    task axi_write;
        input [7:0] addr;
        input [31:0] data;
        input [3:0] strb;
        input [1:0] exp_resp;
        input integer order;
        input integer bdelay;
        input [8*64-1:0] tag;
        integer n;
        reg aw_done, w_done, aw_acc, w_acc, held_ok;
        begin
            awaddr_i = addr;
            wdata_i = data;
            wstrb_i = strb;
            aw_done = 1'b0;
            w_done = 1'b0;
            n = 0;
            while ((!aw_done || !w_done) && n < 20) begin
                awvalid_i = !aw_done && (order != 2 || w_done);
                wvalid_i  = !w_done && (order != 1 || aw_done);
                aw_acc = awvalid_i && awready_o;
                w_acc  = wvalid_i && wready_o;
                cycle;
                if (aw_acc) aw_done = 1'b1;
                if (w_acc) w_done = 1'b1;
                n = n + 1;
            end
            awvalid_i = 1'b0;
            wvalid_i = 1'b0;
            check(aw_done && w_done, {tag, " aw and w accepted"});
            n = 0;
            while (bvalid_o !== 1'b1 && n < 10) begin
                cycle;
                n = n + 1;
            end
            check(bvalid_o === 1'b1, {tag, " bvalid asserted"});
            check(bresp_o === exp_resp, {tag, " bresp value"});
            check(awready_o === 1'b0 && wready_o === 1'b0,
                  {tag, " write readys low while bvalid"});
            held_ok = 1'b1;
            bready_i = 1'b0;
            for (n = 0; n < bdelay; n = n + 1) begin
                cycle;
                if (bvalid_o !== 1'b1 || bresp_o !== exp_resp) held_ok = 1'b0;
            end
            if (bdelay > 0)
                check(held_ok === 1'b1, {tag, " bvalid held under backpressure"});
            bready_i = 1'b1;
            cycle;
            bready_i = 1'b0;
            check(bvalid_o === 1'b0, {tag, " bvalid drops after bready"});
            check(awready_o === 1'b1 && wready_o === 1'b1,
                  {tag, " write readys back after response"});
        end
    endtask

    task axi_read;
        input [7:0] addr;
        input [31:0] exp_data;
        input [1:0] exp_resp;
        input integer rdelay;
        input [8*64-1:0] tag;
        integer n;
        reg ar_done, ar_acc, held_ok;
        begin
            araddr_i = addr;
            ar_done = 1'b0;
            n = 0;
            while (!ar_done && n < 20) begin
                arvalid_i = 1'b1;
                ar_acc = arvalid_i && arready_o;
                cycle;
                if (ar_acc) ar_done = 1'b1;
                n = n + 1;
            end
            arvalid_i = 1'b0;
            check(ar_done === 1'b1, {tag, " ar accepted"});
            check(rvalid_o === 1'b1, {tag, " rvalid cycle after ar"});
            check(rdata_o === exp_data, {tag, " rdata value"});
            check(rresp_o === exp_resp, {tag, " rresp value"});
            check(arready_o === 1'b0, {tag, " arready low while rvalid"});
            held_ok = 1'b1;
            rready_i = 1'b0;
            for (n = 0; n < rdelay; n = n + 1) begin
                cycle;
                if (rvalid_o !== 1'b1 || rdata_o !== exp_data ||
                    rresp_o !== exp_resp) held_ok = 1'b0;
            end
            if (rdelay > 0)
                check(held_ok === 1'b1, {tag, " rvalid held under backpressure"});
            rready_i = 1'b1;
            cycle;
            rready_i = 1'b0;
            check(rvalid_o === 1'b0, {tag, " rvalid drops after rready"});
            check(arready_o === 1'b1, {tag, " arready back after response"});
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
        check(awready_o === 1'b0 && wready_o === 1'b0 && arready_o === 1'b0,
              "readys low during reset");
        check(bvalid_o === 1'b0 && rvalid_o === 1'b0, "valids low during reset");
        check(bresp_o === 2'd0 && rresp_o === 2'd0 && rdata_o === 32'd0,
              "resp and rdata zero during reset");
        rst_n = 1'b1;
        cycle;
        check(awready_o === 1'b1 && wready_o === 1'b1 && arready_o === 1'b1,
              "readys high after reset release");
        axi_read(8'h00, 32'h00000000, 2'b00, 0, "reg0 zero after reset");

        axi_write(8'h00, 32'hDEADBEEF, 4'b1111, 2'b00, 0, 0, "write reg0 simultaneous");
        axi_read (8'h00, 32'hDEADBEEF, 2'b00, 0, "read reg0");
        axi_write(8'h04, 32'h01234567, 4'b1111, 2'b00, 1, 0, "write reg1 aw first");
        axi_read (8'h04, 32'h01234567, 2'b00, 0, "read reg1");
        axi_write(8'h08, 32'h89ABCDEF, 4'b1111, 2'b00, 2, 0, "write reg2 w first");
        axi_read (8'h08, 32'h89ABCDEF, 2'b00, 0, "read reg2");
        axi_write(8'h0C, 32'h5555AAAA, 4'b1111, 2'b00, 0, 0, "write reg3");
        axi_read (8'h0C, 32'h5555AAAA, 2'b00, 0, "read reg3");

        // WSTRB byte lanes.
        axi_write(8'h00, 32'hFFFFFFFF, 4'b0101, 2'b00, 0, 0, "wstrb 0101 write");
        axi_read (8'h00, 32'hDEFFBEFF, 2'b00, 0, "wstrb 0101 lanes");
        axi_write(8'h00, 32'h00000000, 4'b1010, 2'b00, 0, 0, "wstrb 1010 write");
        axi_read (8'h00, 32'h00FF00FF, 2'b00, 0, "wstrb 1010 lanes");
        axi_write(8'h00, 32'hFFFFFFFF, 4'b0000, 2'b00, 0, 0, "wstrb zero write");
        axi_read (8'h00, 32'h00FF00FF, 2'b00, 0, "wstrb zero no change");

        // Ready drops while one write channel waits for the other.
        awaddr_i = 8'h04;
        awvalid_i = 1'b1;
        cycle;
        awvalid_i = 1'b0;
        check(awready_o === 1'b0, "awready drops while aw pending");
        check(wready_o === 1'b1, "wready high while aw pending");
        wdata_i = 32'hA5A5A5A5;
        wstrb_i = 4'b1111;
        wvalid_i = 1'b1;
        cycle;
        wvalid_i = 1'b0;
        check(bvalid_o === 1'b1 && bresp_o === 2'b00, "bvalid after late w");
        bready_i = 1'b1;
        cycle;
        bready_i = 1'b0;
        wdata_i = 32'h5A5A5A5A;
        wstrb_i = 4'b1111;
        wvalid_i = 1'b1;
        cycle;
        wvalid_i = 1'b0;
        check(wready_o === 1'b0, "wready drops while w pending");
        check(awready_o === 1'b1, "awready high while w pending");
        awaddr_i = 8'h04;
        awvalid_i = 1'b1;
        cycle;
        awvalid_i = 1'b0;
        check(bvalid_o === 1'b1 && bresp_o === 2'b00, "bvalid after late aw");
        bready_i = 1'b1;
        cycle;
        bready_i = 1'b0;
        axi_read(8'h04, 32'h5A5A5A5A, 2'b00, 0, "read reg1 after split writes");

        // Response backpressure.
        axi_write(8'h08, 32'h11112222, 4'b1111, 2'b00, 0, 3, "write bready delayed");
        axi_read (8'h08, 32'h11112222, 2'b00, 3, "read rready delayed");

        // Unmapped and unaligned addresses.
        axi_write(8'h10, 32'hFFFFFFFF, 4'b1111, 2'b10, 0, 0, "unmapped write slverr");
        axi_read (8'h00, 32'h00FF00FF, 2'b00, 0, "unmapped write no alias");
        axi_read (8'h10, 32'h00000000, 2'b10, 0, "unmapped read slverr zero");
        axi_write(8'h02, 32'hFFFFFFFF, 4'b1111, 2'b10, 0, 0, "unaligned write slverr");
        axi_read (8'h00, 32'h00FF00FF, 2'b00, 0, "unaligned write no change");
        axi_read (8'h06, 32'h00000000, 2'b10, 0, "unaligned read slverr zero");
        axi_read (8'hFC, 32'h00000000, 2'b10, 0, "far unmapped read slverr");

        // Back-to-back writes then reads.
        axi_write(8'h00, 32'h00000001, 4'b1111, 2'b00, 0, 0, "back to back write 0");
        axi_write(8'h04, 32'h00000002, 4'b1111, 2'b00, 0, 0, "back to back write 1");
        axi_write(8'h08, 32'h00000003, 4'b1111, 2'b00, 0, 0, "back to back write 2");
        axi_write(8'h0C, 32'h00000004, 4'b1111, 2'b00, 0, 0, "back to back write 3");
        axi_read (8'h00, 32'h00000001, 2'b00, 0, "back to back read 0");
        axi_read (8'h04, 32'h00000002, 2'b00, 0, "back to back read 1");
        axi_read (8'h08, 32'h00000003, 2'b00, 0, "back to back read 2");
        axi_read (8'h0C, 32'h00000004, 2'b00, 0, "back to back read 3");

        // Same-edge read and write to one register: read sees old value.
        awaddr_i = 8'h08;
        awvalid_i = 1'b1;
        wdata_i = 32'h99998888;
        wstrb_i = 4'b1111;
        wvalid_i = 1'b1;
        araddr_i = 8'h08;
        arvalid_i = 1'b1;
        cycle;
        awvalid_i = 1'b0;
        wvalid_i = 1'b0;
        arvalid_i = 1'b0;
        check(bvalid_o === 1'b1 && rvalid_o === 1'b1,
              "read and write complete same cycle");
        check(rdata_o === 32'h00000003, "same edge read returns old value");
        bready_i = 1'b1;
        rready_i = 1'b1;
        cycle;
        bready_i = 1'b0;
        rready_i = 1'b0;
        axi_read(8'h08, 32'h99998888, 2'b00, 0, "read sees written value after");

        // Async reset clears registers and channel state.
        axi_write(8'h00, 32'h12345678, 4'b1111, 2'b00, 0, 0, "write before async reset");
        @(negedge clk);
        rst_n = 1'b0;
        #1;
        check(awready_o === 1'b0 && wready_o === 1'b0 && arready_o === 1'b0,
              "async reset drops readys");
        check(bvalid_o === 1'b0 && rvalid_o === 1'b0, "async reset drops valids");
        repeat (2) cycle;
        rst_n = 1'b1;
        cycle;
        axi_read(8'h00, 32'h00000000, 2'b00, 0, "reg0 cleared by async reset");
        axi_read(8'h08, 32'h00000000, 2'b00, 0, "reg2 cleared by async reset");
        axi_write(8'h0C, 32'hCAFEBABE, 4'b1111, 2'b00, 2, 0, "write after async reset");
        axi_read (8'h0C, 32'hCAFEBABE, 2'b00, 0, "usable after async reset");

        $display("checks=%0d errors=%0d", simrun_checks, simrun_errors);
        $finish;
    end
endmodule
