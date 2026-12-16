`timescale 1ns / 1ps
// counter -- tiny self-written module for simrun smoke tests (A1).
// Not company RTL. Width comes from the registered COUNTER_WIDTH
// define (registry whitelist), defaulting to 8.
`ifndef COUNTER_WIDTH
`define COUNTER_WIDTH 8
`endif

module counter (
    input  logic clk,
    input  logic rst_n,
    input  logic en_i,
    output logic [`COUNTER_WIDTH-1:0] count_o,
    output logic overflow_o
);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) count_o <= '0;
    else if (en_i) count_o <= count_o + 1'b1;
  end
  assign overflow_o = en_i && (count_o == {`COUNTER_WIDTH{1'b1}});
endmodule
