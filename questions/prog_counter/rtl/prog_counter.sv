`timescale 1ns / 1ps
// prog_counter -- self-written question-set module (debug loop A2).
// Programmable prescale counter with load and sticky overflow irq.
// Behaviour contract: questions/prog_counter/spec.md.
module prog_counter (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       en_i,
    input  logic [3:0] prescale_i,
    input  logic       load_i,
    input  logic [7:0] load_data_i,
    input  logic       irq_clear_i,
    output logic [7:0] count_o,
    output logic       terminal_o,
    output logic       irq_o
);
  logic [3:0] div_cnt;
  logic       tick;

  assign tick = en_i && (div_cnt == prescale_i);
  assign terminal_o = (count_o == 8'hFF);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      count_o <= 8'h00;
      div_cnt <= 4'h0;
      irq_o   <= 1'b0;
    end else if (load_i) begin
      count_o <= load_data_i;
      div_cnt <= 4'h0;
      if (irq_clear_i) irq_o <= 1'b0;
    end else begin
      if (irq_clear_i) begin
        irq_o <= 1'b0;
      end else if (tick && count_o == 8'hFF) begin
        irq_o <= 1'b1;
      end
      if (en_i) begin
        if (tick) begin
          div_cnt <= 4'h0;
          count_o <= count_o + 8'h01;
        end else begin
          div_cnt <= div_cnt + 4'h1;
        end
      end
    end
  end
endmodule
