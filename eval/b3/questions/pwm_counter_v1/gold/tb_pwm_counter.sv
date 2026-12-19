`timescale 1ns / 1ps
// tb_pwm_counter -- gold self-checking TB for pwm_counter_v1.
module tb_pwm_counter;
  logic clk, rst_n, enable_i, pwm_o, period_done_o;
  logic [7:0] period_i, duty_i;
  integer simrun_checks;
  integer simrun_errors;

  pwm_counter dut (
      .clk(clk), .rst_n(rst_n), .enable_i(enable_i),
      .period_i(period_i), .duty_i(duty_i),
      .pwm_o(pwm_o), .period_done_o(period_done_o)
  );

  initial clk = 1'b0;
  always #5 clk = ~clk;

  task automatic step(input integer n);
    integer k;
    begin
      for (k = 0; k < n; k = k + 1) @(posedge clk);
      #1;
    end
  endtask

  task automatic check_out(input logic exp_pwm, input logic exp_done,
                           input string what);
    begin
      simrun_checks = simrun_checks + 1;
      if (pwm_o !== exp_pwm) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: pwm_o=%b expected=%b", what, pwm_o, exp_pwm);
      end
      simrun_checks = simrun_checks + 1;
      if (period_done_o !== exp_done) begin
        simrun_errors = simrun_errors + 1;
        $display("ERROR %s: period_done_o=%b expected=%b",
                 what, period_done_o, exp_done);
      end
    end
  endtask

  task automatic restart(input integer period, input integer duty);
    begin
      enable_i = 1'b0;
      period_i = period[7:0];
      duty_i = duty[7:0];
      step(1);
      enable_i = 1'b1;
    end
  endtask

  initial begin
    simrun_checks = 0; simrun_errors = 0;
    rst_n = 1'b0; enable_i = 1'b0; period_i = 8'd4; duty_i = 8'd2;
    step(2);
    check_out(1'b0, 1'b0, "outputs after reset");
    rst_n = 1'b1;
    step(2);
    check_out(1'b0, 1'b0, "idle while disabled");

    // Basic period 4 duty 2, repeating; done pulses on the
    // completing edge, which starts the next period.
    enable_i = 1'b1;
    step(1); check_out(1'b1, 1'b0, "period start high");
    step(1); check_out(1'b1, 1'b0, "duty second cycle high");
    step(1); check_out(1'b0, 1'b0, "duty elapsed low");
    step(1); check_out(1'b0, 1'b0, "period last cycle low");
    step(1); check_out(1'b1, 1'b1, "done pulse starts next period");
    step(1); check_out(1'b1, 1'b0, "done pulse lasts one cycle");

    // Mid-period config change applies only from the next period:
    // current period stays 4/2, next becomes 6/1.
    period_i = 8'd6; duty_i = 8'd1;
    step(1); check_out(1'b0, 1'b0, "config change not live low");
    step(1); check_out(1'b0, 1'b0, "old period completes on old length");
    step(1); check_out(1'b1, 1'b1, "new config latched at period start");
    step(1); check_out(1'b0, 1'b0, "new duty one cycle only");
    step(4); check_out(1'b0, 1'b0, "new period last cycle");
    step(1); check_out(1'b1, 1'b1, "new period length six done");

    // Disable mid-period abandons it; re-enable starts fresh.
    step(1); check_out(1'b0, 1'b0, "running before disable");
    enable_i = 1'b0;
    step(1); check_out(1'b0, 1'b0, "disable forces pwm low no done");
    step(2); check_out(1'b0, 1'b0, "stays idle while disabled");
    period_i = 8'd4; duty_i = 8'd2;
    enable_i = 1'b1;
    step(1); check_out(1'b1, 1'b0, "fresh start after re-enable");
    step(1); check_out(1'b1, 1'b0, "fresh duty second cycle");
    // Disable at phase 1 and re-enable: fresh start, not resume.
    enable_i = 1'b0;
    step(1); check_out(1'b0, 1'b0, "disable at phase one");
    enable_i = 1'b1;
    step(1); check_out(1'b1, 1'b0, "re-enable restarts not resumes");
    step(1); check_out(1'b1, 1'b0, "restarted duty second cycle");
    step(1); check_out(1'b0, 1'b0, "restarted duty elapsed");

    // Duty 0: pwm always low, done still pulses each period.
    restart(3, 0);
    step(1); check_out(1'b0, 1'b0, "duty zero start low");
    step(1); check_out(1'b0, 1'b0, "duty zero mid low");
    step(1); check_out(1'b0, 1'b0, "duty zero last low");
    step(1); check_out(1'b0, 1'b1, "duty zero done pulses");
    step(1); check_out(1'b0, 1'b0, "duty zero done one cycle");

    // Duty above period: pwm continuously high, done still pulses.
    restart(3, 5);
    step(1); check_out(1'b1, 1'b0, "over duty start high");
    step(1); check_out(1'b1, 1'b0, "over duty mid high");
    step(1); check_out(1'b1, 1'b0, "over duty last high");
    step(1); check_out(1'b1, 1'b1, "over duty done high across boundary");
    step(1); check_out(1'b1, 1'b0, "over duty stays high");

    // Duty equal to period: also continuously high.
    restart(2, 2);
    step(1); check_out(1'b1, 1'b0, "full duty start high");
    step(1); check_out(1'b1, 1'b0, "full duty last high");
    step(1); check_out(1'b1, 1'b1, "full duty done pulses");

    // Period 1: completes every cycle; duty 0 next period low.
    restart(1, 1);
    step(1); check_out(1'b1, 1'b0, "period one start");
    step(1); check_out(1'b1, 1'b1, "period one done every cycle");
    step(1); check_out(1'b1, 1'b1, "period one done again");
    duty_i = 8'd0;
    step(1); check_out(1'b0, 1'b1, "period one duty zero latched");
    step(1); check_out(1'b0, 1'b1, "period one duty zero done again");

    // Period 0: no period, no done; nonzero period while enabled
    // starts a period at that edge.
    restart(0, 2);
    step(1); check_out(1'b0, 1'b0, "period zero idle");
    step(2); check_out(1'b0, 1'b0, "period zero no done");
    period_i = 8'd2;
    step(1); check_out(1'b1, 1'b0, "nonzero period starts while enabled");
    step(1); check_out(1'b1, 1'b0, "started period second cycle");
    step(1); check_out(1'b1, 1'b1, "started period done");

    // Period becomes 0 at completion: done pulses for the
    // completed period, then idle until nonzero again.
    period_i = 8'd0; duty_i = 8'd1;
    step(1); check_out(1'b1, 1'b0, "old period finishes despite zero config");
    step(1); check_out(1'b0, 1'b1, "done pulses then period zero idle");
    step(2); check_out(1'b0, 1'b0, "idle after period zero");
    period_i = 8'd2;
    step(1); check_out(1'b1, 1'b0, "restart from period zero idle");
    step(1); check_out(1'b0, 1'b0, "restarted duty elapsed");
    // Enable low on the completing edge suppresses done.
    enable_i = 1'b0;
    step(1); check_out(1'b0, 1'b0, "disable on completing edge no done");
    enable_i = 1'b1;
    step(1); check_out(1'b1, 1'b0, "fresh start after suppressed done");

    // Asynchronous reset mid-period; period restarts after release
    // while enable stays high.
    restart(4, 3);
    step(1); check_out(1'b1, 1'b0, "running before async reset");
    step(1); check_out(1'b1, 1'b0, "still running before async reset");
    @(negedge clk);
    rst_n = 1'b0;
    #1;
    check_out(1'b0, 1'b0, "async reset forces outputs low");
    step(1);
    @(negedge clk);
    rst_n = 1'b1;
    step(1); check_out(1'b1, 1'b0, "period starts after reset release");
    step(1); check_out(1'b1, 1'b0, "post reset duty second cycle");
    step(1); check_out(1'b1, 1'b0, "post reset duty third cycle");
    step(1); check_out(1'b0, 1'b0, "post reset duty elapsed");
    enable_i = 1'b0;
    step(1); check_out(1'b0, 1'b0, "final disable idle");

    $display("tb_pwm_counter done checks=%0d errors=%0d",
             simrun_checks, simrun_errors);
    $finish;
  end

  initial begin
    #200000;
    simrun_checks = simrun_checks + 1;
    simrun_errors = simrun_errors + 1;
    $display("ERROR tb_pwm_counter watchdog timeout");
    $finish;
  end
endmodule
