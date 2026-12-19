// Generated assertion example (observation only).
module counter_sva (input logic clk, input logic rst_n,
                    input logic [7:0] count_o);
  always @(posedge clk) begin
    if (!rst_n && count_o !== 8'd0)
      $display("assert: count not cleared in reset");
  end
endmodule
