// Mutant m3_empty_asserts_one_early of async_fifo (single-point mutation of gold RTL).
// async_fifo: dual-clock FIFO, depth 8. Gray-code pointers cross each
// domain boundary through two-flop synchronizers (declared structure,
// see spec async_fifo_v1 constraint zone). Flags are conservative:
// full/empty may lag the other domain but never in the unsafe direction.
module async_fifo #(
    parameter DATA_WIDTH = 8,
    parameter DEPTH = 8
) (
    input  wire                  wr_clk,
    input  wire                  wr_rst_n,
    input  wire                  wr_en_i,
    input  wire [DATA_WIDTH-1:0] wr_data_i,
    output reg                   wr_full_o,
    input  wire                  rd_clk,
    input  wire                  rd_rst_n,
    input  wire                  rd_en_i,
    output wire [DATA_WIDTH-1:0] rd_data_o,
    output reg                   rd_empty_o
);
    localparam AW = 3;  // log2(DEPTH); pointers are AW+1 bits

    reg [DATA_WIDTH-1:0] mem [0:DEPTH-1];

    reg [AW:0] wr_bin, wr_gray;
    reg [AW:0] rd_bin, rd_gray;
    reg [AW:0] rd_gray_sync1, rd_gray_sync2;  // into wr domain
    reg [AW:0] wr_gray_sync1, wr_gray_sync2;  // into rd domain

    function [AW:0] bin2gray;
        input [AW:0] bin;
        begin
            bin2gray = bin ^ (bin >> 1);
        end
    endfunction

    wire wr_accept = wr_en_i && !wr_full_o;
    wire rd_accept = rd_en_i && !rd_empty_o;

    wire [AW:0] wr_bin_next  = wr_bin + {{AW{1'b0}}, wr_accept};
    wire [AW:0] wr_gray_next = bin2gray(wr_bin_next);
    wire        wr_full_next = (wr_gray_next ==
                                {~rd_gray_sync2[AW:AW-1],
                                 rd_gray_sync2[AW-2:0]});

    wire [AW:0] rd_bin_next  = rd_bin + {{AW{1'b0}}, rd_accept};
    wire [AW:0] rd_gray_next = bin2gray(rd_bin_next);
    wire        rd_empty_next = (bin2gray(rd_bin_next + {{AW{1'b0}}, 1'b1}) == wr_gray_sync2);

    assign rd_data_o = mem[rd_bin[AW-1:0]];

    always @(posedge wr_clk) begin
        if (wr_accept)
            mem[wr_bin[AW-1:0]] <= wr_data_i;
    end

    always @(posedge wr_clk or negedge wr_rst_n) begin
        if (!wr_rst_n) begin
            wr_bin        <= {(AW+1){1'b0}};
            wr_gray       <= {(AW+1){1'b0}};
            wr_full_o     <= 1'b0;
            rd_gray_sync1 <= {(AW+1){1'b0}};
            rd_gray_sync2 <= {(AW+1){1'b0}};
        end else begin
            wr_bin        <= wr_bin_next;
            wr_gray       <= wr_gray_next;
            wr_full_o     <= wr_full_next;
            rd_gray_sync1 <= rd_gray;
            rd_gray_sync2 <= rd_gray_sync1;
        end
    end

    always @(posedge rd_clk or negedge rd_rst_n) begin
        if (!rd_rst_n) begin
            rd_bin        <= {(AW+1){1'b0}};
            rd_gray       <= {(AW+1){1'b0}};
            rd_empty_o    <= 1'b1;
            wr_gray_sync1 <= {(AW+1){1'b0}};
            wr_gray_sync2 <= {(AW+1){1'b0}};
        end else begin
            rd_bin        <= rd_bin_next;
            rd_gray       <= rd_gray_next;
            rd_empty_o    <= rd_empty_next;
            wr_gray_sync1 <= wr_gray;
            wr_gray_sync2 <= wr_gray_sync1;
        end
    end
endmodule
