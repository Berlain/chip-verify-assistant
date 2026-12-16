`timescale 1ns / 1ps
// sync_fifo -- self-written question-set module (debug loop A2).
// Depth-8 synchronous FIFO. Contract: questions/sync_fifo/spec.md.
module sync_fifo (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       wr_en_i,
    input  logic [7:0] din_i,
    input  logic       rd_en_i,
    input  logic       flag_clear_i,
    output logic [7:0] dout_o,
    output logic       full_o,
    output logic       empty_o,
    output logic [3:0] count_o,
    output logic       overflow_o,
    output logic       underflow_o
);
  localparam int DEPTH = 8;

  logic [7:0] mem [DEPTH];
  logic [2:0] wr_ptr;
  logic [2:0] rd_ptr;
  logic       wr_accept;
  logic       rd_accept;

  assign full_o  = (count_o == 4'd8);
  assign empty_o = (count_o == 4'd0);
  assign rd_accept = rd_en_i && !empty_o;
  assign wr_accept = wr_en_i && (!full_o || rd_accept);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wr_ptr      <= 3'd0;
      rd_ptr      <= 3'd0;
      count_o     <= 4'd0;
      dout_o      <= 8'h00;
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
        wr_ptr <= wr_ptr + 3'd1;
      end
      if (rd_accept) begin
        dout_o <= mem[rd_ptr];
        rd_ptr <= rd_ptr + 3'd1;
      end
      case ({wr_accept, rd_accept})
        2'b10:   count_o <= count_o + 4'd1;
        2'b01:   count_o <= count_o - 4'd1;
        default: count_o <= count_o;
      endcase
    end
  end
endmodule
