`timescale 1ns / 1ps
// sync_fifo_af -- mutant m5_dout_cleared_without_read of gold RTL for sync_fifo_af_v1 (B3d L1 control set).
module sync_fifo_af #(
    parameter int DEPTH = 8,
    parameter int DATA_WIDTH = 8,
    parameter int ALMOST_FULL_LEVEL = 6,
    parameter int ALMOST_EMPTY_LEVEL = 2
) (
    input  logic                    clk,
    input  logic                    rst_n,
    input  logic                    wr_en_i,
    input  logic [DATA_WIDTH-1:0]   din_i,
    input  logic                    rd_en_i,
    input  logic                    flag_clear_i,
    output logic [DATA_WIDTH-1:0]   dout_o,
    output logic                    full_o,
    output logic                    empty_o,
    output logic                    almost_full_o,
    output logic                    almost_empty_o,
    output logic [$clog2(DEPTH+1)-1:0] count_o,
    output logic                    overflow_o,
    output logic                    underflow_o
);
  localparam int PTR_W = $clog2(DEPTH);
  localparam int COUNT_W = $clog2(DEPTH + 1);
  localparam logic [COUNT_W-1:0] DEPTH_C = COUNT_W'(DEPTH);
  localparam logic [COUNT_W-1:0] AF_C = COUNT_W'(ALMOST_FULL_LEVEL);
  localparam logic [COUNT_W-1:0] AE_C = COUNT_W'(ALMOST_EMPTY_LEVEL);

  logic [DATA_WIDTH-1:0] mem [DEPTH];
  logic [PTR_W-1:0] wr_ptr;
  logic [PTR_W-1:0] rd_ptr;
  logic             wr_accept;
  logic             rd_accept;

  assign full_o         = (count_o == DEPTH_C);
  assign empty_o        = (count_o == '0);
  assign almost_full_o  = (count_o >= AF_C);
  assign almost_empty_o = (count_o <= AE_C);
  assign rd_accept = rd_en_i && !empty_o;
  assign wr_accept = wr_en_i && (!full_o || rd_accept);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wr_ptr      <= '0;
      rd_ptr      <= '0;
      count_o     <= '0;
      dout_o      <= '0;
      overflow_o  <= 1'b0;
      underflow_o <= 1'b0;
    end else begin
      if (flag_clear_i) begin
        overflow_o  <= 1'b0;
        underflow_o <= 1'b0;
      end else begin
        if (wr_en_i && full_o && !rd_accept) overflow_o <= 1'b1;
        if (rd_en_i && empty_o) underflow_o <= 1'b1;
      end
      if (wr_accept) begin
        mem[wr_ptr] <= din_i;
        wr_ptr <= wr_ptr + 1'b1;
      end
      if (rd_accept) begin
        dout_o <= mem[rd_ptr];
        rd_ptr <= rd_ptr + 1'b1;
      end else begin
        dout_o <= '0;
      end
      case ({wr_accept, rd_accept})
        2'b10:   count_o <= count_o + 1'b1;
        2'b01:   count_o <= count_o - 1'b1;
        2'b11:   count_o <= count_o;
        default: count_o <= count_o;
      endcase
    end
  end
endmodule
