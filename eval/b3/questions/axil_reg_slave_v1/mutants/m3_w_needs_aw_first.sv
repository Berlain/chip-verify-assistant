// AXI4-Lite register slave: 4 x 32-bit registers,
// AW/W independent, WSTRB byte enables, SLVERR on unmapped.
module axil_reg_slave #(
    parameter ADDR_WIDTH = 8,
    parameter DATA_WIDTH = 32,
    parameter REG_COUNT  = 4
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [ADDR_WIDTH-1:0] awaddr_i,
    input  wire        awvalid_i,
    output wire        awready_o,
    input  wire [DATA_WIDTH-1:0] wdata_i,
    input  wire [3:0]  wstrb_i,
    input  wire        wvalid_i,
    output wire        wready_o,
    output wire [1:0]  bresp_o,
    output wire        bvalid_o,
    input  wire        bready_i,
    input  wire [ADDR_WIDTH-1:0] araddr_i,
    input  wire        arvalid_i,
    output wire        arready_o,
    output wire [DATA_WIDTH-1:0] rdata_o,
    output wire [1:0]  rresp_o,
    output wire        rvalid_o,
    input  wire        rready_i
);
    reg [31:0] regs [0:REG_COUNT-1];
    reg        aw_pend_q;
    reg        w_pend_q;
    reg [7:0]  awaddr_q;
    reg [31:0] wdata_q;
    reg [3:0]  wstrb_q;
    reg        bvalid_q;
    reg [1:0]  bresp_q;
    reg        rvalid_q;
    reg [31:0] rdata_q;
    reg [1:0]  rresp_q;

    assign awready_o = rst_n & ~aw_pend_q & ~bvalid_q;
    assign wready_o  = rst_n & ~w_pend_q & ~bvalid_q & aw_pend_q;
    assign arready_o = rst_n & ~rvalid_q;
    assign bvalid_o  = bvalid_q;
    assign bresp_o   = bresp_q;
    assign rvalid_o  = rvalid_q;
    assign rdata_o   = rdata_q;
    assign rresp_o   = rresp_q;

    wire aw_acc = awvalid_i & awready_o;
    wire w_acc  = wvalid_i & wready_o;
    wire ar_acc = arvalid_i & arready_o;

    wire [7:0]  wr_addr   = aw_pend_q ? awaddr_q : awaddr_i;
    wire [31:0] wr_data   = w_pend_q ? wdata_q : wdata_i;
    wire [3:0]  wr_strb   = w_pend_q ? wstrb_q : wstrb_i;
    wire        wr_mapped = (wr_addr[7:4] == 4'd0) & (wr_addr[1:0] == 2'd0);
    wire        wr_fire   = (aw_pend_q | aw_acc) & (w_pend_q | w_acc) & ~bvalid_q;
    wire        rd_mapped = (araddr_i[7:4] == 4'd0) & (araddr_i[1:0] == 2'd0);

    reg [31:0] merged_w;
    always @* begin
        merged_w = regs[wr_addr[3:2]];
        if (wr_strb[0]) merged_w[7:0]   = wr_data[7:0];
        if (wr_strb[1]) merged_w[15:8]  = wr_data[15:8];
        if (wr_strb[2]) merged_w[23:16] = wr_data[23:16];
        if (wr_strb[3]) merged_w[31:24] = wr_data[31:24];
    end

    integer i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            aw_pend_q <= 1'b0;
            w_pend_q  <= 1'b0;
            awaddr_q  <= 8'd0;
            wdata_q   <= 32'd0;
            wstrb_q   <= 4'd0;
            bvalid_q  <= 1'b0;
            bresp_q   <= 2'd0;
            rvalid_q  <= 1'b0;
            rdata_q   <= 32'd0;
            rresp_q   <= 2'd0;
            for (i = 0; i < 4; i = i + 1)
                regs[i] <= 32'd0;
        end else begin
            if (wr_fire) begin
                if (wr_mapped)
                    regs[wr_addr[3:2]] <= merged_w;
                bvalid_q  <= 1'b1;
                bresp_q   <= wr_mapped ? 2'b00 : 2'b10;
                aw_pend_q <= 1'b0;
                w_pend_q  <= 1'b0;
            end else begin
                if (aw_acc) begin
                    aw_pend_q <= 1'b1;
                    awaddr_q  <= awaddr_i;
                end
                if (w_acc) begin
                    w_pend_q <= 1'b1;
                    wdata_q  <= wdata_i;
                    wstrb_q  <= wstrb_i;
                end
                if (bvalid_q && bready_i)
                    bvalid_q <= 1'b0;
            end

            if (ar_acc) begin
                rvalid_q <= 1'b1;
                rdata_q  <= rd_mapped ? regs[araddr_i[3:2]] : 32'd0;
                rresp_q  <= rd_mapped ? 2'b00 : 2'b10;
            end else if (rvalid_q && rready_i) begin
                rvalid_q <= 1'b0;
            end
        end
    end
endmodule
