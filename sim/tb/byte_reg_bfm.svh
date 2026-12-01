// Shared helpers for byte_reg. Included inside each testbench module.
// Assumes: clk_i, rst_ni, we_i, wdata_i, rdata_o exist in the enclosing module.

task automatic tick(int n = 1);
  begin
    repeat (n) @(posedge clk_i);
  end
endtask

task automatic apply_reset;
  begin
    rst_ni  = 1'b0;
    we_i    = 1'b0;
    wdata_i = 8'h00;
    tick(2);
    rst_ni  = 1'b1;
    tick(2);
  end
endtask

task automatic write_byte(input logic [7:0] data);
  begin
    @(negedge clk_i);
    wdata_i = data;
    we_i    = 1'b1;
    @(posedge clk_i);
    @(negedge clk_i);
    we_i    = 1'b0;
  end
endtask
