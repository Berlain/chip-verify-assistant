`timescale 1ns / 1ps
// down_counter -- mutant m3_zero_flag_set_on_load_zero of gold RTL for down_counter_v1 (B3d L1 control set).
module down_counter #(
    parameter int COUNT_WIDTH = 8,
    parameter int PRESCALE_WIDTH = 4
) (
    input  logic                      clk,
    input  logic                      rst_n,
    input  logic                      en_i,
    input  logic [PRESCALE_WIDTH-1:0] prescale_i,
    input  logic                      load_i,
    input  logic [COUNT_WIDTH-1:0]    load_data_i,
    input  logic                      zero_clear_i,
    output logic [COUNT_WIDTH-1:0]    count_o,
    output logic                      zero_o,
    output logic                      zero_flag_o,
    output logic                      borrow_o
);
  logic [PRESCALE_WIDTH-1:0] div_cnt;
  logic                      tick;

  assign tick = en_i && (div_cnt == prescale_i);
  assign zero_o = (count_o == '0);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      count_o     <= '0;
      div_cnt     <= '0;
      zero_flag_o <= 1'b0;
      borrow_o    <= 1'b0;
    end else if (load_i) begin
      count_o  <= load_data_i;
      div_cnt  <= '0;
      borrow_o <= 1'b0;
      if (zero_clear_i) zero_flag_o <= 1'b0;
      else if (load_data_i == '0) zero_flag_o <= 1'b1;
    end else begin
      borrow_o <= 1'b0;
      if (zero_clear_i) begin
        zero_flag_o <= 1'b0;
      end else if (tick && count_o == COUNT_WIDTH'(1)) begin
        zero_flag_o <= 1'b1;
      end
      if (tick && count_o == '0) borrow_o <= 1'b1;
      if (en_i) begin
        if (tick) begin
          div_cnt <= '0;
          count_o <= count_o - 1'b1;
        end else begin
          div_cnt <= div_cnt + 1'b1;
        end
      end
    end
  end
endmodule
