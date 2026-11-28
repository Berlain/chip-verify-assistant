// i2c_lite_target — compact, Verilator-compilable I2C-like target (slave).
//
// Synthetic open-source teaching DUT for the opensim prototype in this repo.
// Not OpenTitan I2C, not company RTL, and not a stand-in for UVM / dvsim / VCS.
//
// Clocked bit-level protocol (controller drives scl_i / sda_i; an external
// pull-up is assumed). The target:
//   * detects START (SDA falls while SCL is high) and STOP (SDA rises, SCL high)
//   * samples 8 address+R/W bits on SCL rising edges
//   * ACKs by driving SDA low (sda_oe=1) when the 7-bit address matches ADDR
//   * NACKs unknown addresses (sda_oe stays 0)
//   * after an ACK, asserts stretch_o for STRETCH_CYCLES clocks
//   * raises timeout_o if stretch reaches TIMEOUT_CYCLES
//
// SEED_BUG_INVERT_ADDR is the scripted autofix hook. Golden DUT leaves it at 0.
// The autofix demo copies this file and sets it to 1, which makes the target
// NACK its own address; the scripted repair flips it back. That loop is not
// general automatic debug of arbitrary RTL.

`timescale 1ns / 1ps

module i2c_lite_target #(
    parameter logic [6:0]     ADDR                 = 7'h42,
    parameter int unsigned    STRETCH_CYCLES       = 4,
    parameter int unsigned    TIMEOUT_CYCLES       = 16,
    parameter bit             SEED_BUG_INVERT_ADDR = 1'b0
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       scl_i,
    input  logic       sda_i,
    output logic       sda_oe,
    output logic       stretch_o,
    output logic       timeout_o,
    output logic       busy_o,
    output logic [7:0] last_byte_o,
    output logic       ack_ok_o
);

    typedef enum logic [2:0] {
        ST_IDLE    = 3'd0,
        ST_ADDR    = 3'd1,
        ST_ACK     = 3'd2,
        ST_STRETCH = 3'd3,
        ST_WAIT    = 3'd4
    } state_e;

    state_e            state;
    logic              scl_q, sda_q;
    logic [7:0]        shreg;
    logic [3:0]        bit_cnt;
    logic [15:0]       stretch_cnt;
    logic [6:0]        expect_addr;
    logic              addr_match;

    wire start_d = scl_i & scl_q & ~sda_i & sda_q;
    wire stop_d  = scl_i & scl_q &  sda_i & ~sda_q;
    wire scl_rise = scl_i & ~scl_q;
    wire scl_fall = ~scl_i & scl_q;

    always_comb begin
        expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;
        addr_match  = (shreg[7:1] == expect_addr);
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            scl_q       <= 1'b1;
            sda_q       <= 1'b1;
            state       <= ST_IDLE;
            shreg       <= '0;
            bit_cnt     <= '0;
            stretch_cnt <= '0;
            sda_oe      <= 1'b0;
            stretch_o   <= 1'b0;
            timeout_o   <= 1'b0;
            busy_o      <= 1'b0;
            last_byte_o <= '0;
            ack_ok_o    <= 1'b0;
        end else begin
            scl_q <= scl_i;
            sda_q <= sda_i;

            if (start_d) begin
                state       <= ST_ADDR;
                shreg       <= '0;
                bit_cnt     <= '0;
                stretch_cnt <= '0;
                sda_oe      <= 1'b0;
                stretch_o   <= 1'b0;
                timeout_o   <= 1'b0;
                busy_o      <= 1'b1;
                ack_ok_o    <= 1'b0;
            end else if (stop_d) begin
                state     <= ST_IDLE;
                sda_oe    <= 1'b0;
                stretch_o <= 1'b0;
                busy_o    <= 1'b0;
            end else begin
                unique case (state)
                    ST_IDLE: begin
                        sda_oe    <= 1'b0;
                        stretch_o <= 1'b0;
                        busy_o    <= 1'b0;
                    end
                    ST_ADDR: begin
                        if (scl_rise) begin
                            shreg <= {shreg[6:0], sda_i};
                            if (bit_cnt == 4'd7) begin
                                bit_cnt <= '0;
                                state   <= ST_ACK;
                            end else begin
                                bit_cnt <= bit_cnt + 4'd1;
                            end
                        end
                    end
                    ST_ACK: begin
                        // Entered with SCL still high after the 8th address bit.
                        // On the first SCL fall, start driving ACK (if match).
                        // On the second SCL fall (end of ACK pulse), release
                        // SDA and optionally enter stretch.
                        if (scl_fall) begin
                            if (bit_cnt == 4'd0) begin
                                sda_oe      <= addr_match;
                                ack_ok_o    <= addr_match;
                                last_byte_o <= shreg;
                                bit_cnt     <= 4'd1;
                            end else begin
                                sda_oe <= 1'b0;
                                if (ack_ok_o) begin
                                    state       <= ST_STRETCH;
                                    stretch_cnt <= '0;
                                    stretch_o   <= 1'b1;
                                end else begin
                                    state <= ST_WAIT;
                                end
                            end
                        end
                    end
                    ST_STRETCH: begin
                        stretch_o   <= 1'b1;
                        stretch_cnt <= stretch_cnt + 16'd1;
                        if (32'(stretch_cnt) + 32'd1 >= TIMEOUT_CYCLES) begin
                            timeout_o <= 1'b1;
                        end
                        if (32'(stretch_cnt) + 32'd1 >= STRETCH_CYCLES) begin
                            stretch_o <= 1'b0;
                            state     <= ST_WAIT;
                        end
                    end
                    ST_WAIT: begin
                        sda_oe    <= 1'b0;
                        stretch_o <= 1'b0;
                    end
                    default: state <= ST_IDLE;
                endcase
            end
        end
    end

endmodule
