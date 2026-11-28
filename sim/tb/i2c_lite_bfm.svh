// Shared bit-bang helpers. Included inside each testbench module.
// Assumes: clk, rst_n, scl_i, sda_i, sda_oe, stretch_o exist in the enclosing module.

task automatic tick(int n = 1);
  begin
    repeat (n) @(posedge clk);
  end
endtask

task automatic apply_reset;
  begin
    rst_n = 1'b0;
    scl_i = 1'b1;
    sda_i = 1'b1;
    tick(4);
    rst_n = 1'b1;
    tick(2);
  end
endtask

task automatic wait_stretch;
  begin
    // If the target is stretching, do not raise SCL until it releases.
    while (stretch_o) tick(1);
  end
endtask

task automatic i2c_start;
  begin
    scl_i = 1'b1;
    sda_i = 1'b1;
    tick(2);
    sda_i = 1'b0;
    tick(2);
    scl_i = 1'b0;
    tick(2);
  end
endtask

task automatic i2c_stop;
  begin
    wait_stretch();
    scl_i = 1'b0;
    sda_i = 1'b0;
    tick(2);
    scl_i = 1'b1;
    tick(2);
    sda_i = 1'b1;
    tick(2);
  end
endtask

task automatic i2c_write_bit(input logic val);
  begin
    scl_i = 1'b0;
    tick(1);
    sda_i = val;
    tick(1);
    wait_stretch();
    scl_i = 1'b1;
    tick(2);
    scl_i = 1'b0;
    tick(1);
  end
endtask

task automatic i2c_write_byte(input logic [7:0] b);
  integer i;
  begin
    for (i = 7; i >= 0; i = i - 1) i2c_write_bit(b[i]);
  end
endtask

// Drive SDA high (pull-up) in the ACK slot and sample sda_oe.
// acked==1 means the target drove ACK (SDA low).
task automatic i2c_sample_ack(output logic acked);
  begin
    scl_i = 1'b0;
    sda_i = 1'b1;
    tick(2);
    wait_stretch();
    scl_i = 1'b1;
    tick(1);
    acked = sda_oe;
    tick(1);
    scl_i = 1'b0;
    tick(2);
  end
endtask

function automatic [7:0] addr_byte(input logic [6:0] addr, input logic we);
  begin
    addr_byte = {addr, we};
  end
endfunction
