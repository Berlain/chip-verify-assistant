`timescale 1ns / 1ps
// pwm_counter -- mutant m3_config_not_latched of gold RTL for pwm_counter_v1 (B3d L1 control set).
module pwm_counter #(
    parameter int WIDTH = 8
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             enable_i,
    input  logic [WIDTH-1:0] period_i,
    input  logic [WIDTH-1:0] duty_i,
    output logic             pwm_o,
    output logic             period_done_o
);
  logic             running;
  logic [WIDTH-1:0] phase;
  logic [WIDTH-1:0] period_lat;
  logic [WIDTH-1:0] duty_lat;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      running       <= 1'b0;
      phase         <= '0;
      period_lat    <= '0;
      duty_lat      <= '0;
      pwm_o         <= 1'b0;
      period_done_o <= 1'b0;
    end else if (!enable_i) begin
      running       <= 1'b0;
      phase         <= '0;
      pwm_o         <= 1'b0;
      period_done_o <= 1'b0;
    end else if (!running) begin
      period_done_o <= 1'b0;
      if (period_i != '0) begin
        running    <= 1'b1;
        phase      <= '0;
        period_lat <= period_i;
        duty_lat   <= duty_i;
        pwm_o      <= (duty_i != '0);
      end else begin
        pwm_o <= 1'b0;
      end
    end else if (phase == period_lat - 1'b1) begin
      // Period completes on this edge; next period starts here.
      period_done_o <= 1'b1;
      if (period_i != '0) begin
        running    <= 1'b1;
        phase      <= '0;
        period_lat <= period_i;
        duty_lat   <= duty_i;
        pwm_o      <= (duty_i != '0);
      end else begin
        running <= 1'b0;
        phase   <= '0;
        pwm_o   <= 1'b0;
      end
    end else begin
      period_done_o <= 1'b0;
      phase         <= phase + 1'b1;
      period_lat    <= period_i;
      duty_lat      <= duty_i;
      pwm_o         <= ((phase + 1'b1) < duty_i);
    end
  end
endmodule
