// byte_reg — tiny clocked register for opensim auto-TB generality tests.
//
// Synthetic open-source teaching DUT. Not I2C, not company RTL, and not a
// stand-in for UVM / APB VIP / VCS. Clock and reset are deliberately named
// clk_i / rst_ni (not clk / rst_n) so include-order guards cannot special-case
// the I2C teaching DUT alone.
//
// On each rising clk_i, if rst_ni is low the register clears; else a write
// (we_i) updates rdata_o from wdata_i.

`timescale 1ns / 1ps

module byte_reg (
    input  logic       clk_i,
    input  logic       rst_ni,
    input  logic       we_i,
    input  logic [7:0] wdata_i,
    output logic [7:0] rdata_o
);

    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (!rst_ni) rdata_o <= 8'h00;
        else if (we_i) rdata_o <= wdata_i;
    end

endmodule
