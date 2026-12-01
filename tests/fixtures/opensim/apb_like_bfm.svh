// Tiny header used only to test identifier inference (no Assumes comment).

task automatic tick(int n = 1);
  begin
    repeat (n) @(posedge pclk);
  end
endtask

task automatic apply_reset;
  begin
    presetn = 1'b0;
    tick(2);
    presetn = 1'b1;
    tick(2);
  end
endtask
