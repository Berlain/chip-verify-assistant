// Generated TB example: observation only, never the verdict (H1).
module counter_tb;
  logic clk, rst_n, en_i, overflow_o;
  logic [7:0] count_o;
  counter dut (.clk(clk), .rst_n(rst_n), .en_i(en_i),
               .count_o(count_o), .overflow_o(overflow_o));
  initial clk = 1'b0;
  always #5 clk = ~clk;
  initial begin
    rst_n = 1'b0; en_i = 1'b1;
    repeat (2) @(posedge clk);
    rst_n = 1'b1;
    repeat (4) @(posedge clk);
    $display("counter_tb count_o=%0d", count_o);
    $finish;
  end
endmodule
