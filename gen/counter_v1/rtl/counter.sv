// Generated-artifact example for the B1 gate (self-written stand-in).
module counter (
    input  logic clk,
    input  logic rst_n,
    input  logic en_i,
    output logic [7:0] count_o,
    output logic overflow_o
);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) count_o <= 8'd0;
    else if (en_i) count_o <= count_o + 8'd1;
  end
  assign overflow_o = en_i && (count_o == 8'hff);
endmodule
