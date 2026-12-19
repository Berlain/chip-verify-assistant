// I2C target subset: 7-bit address, 4-byte register file,
// open-drain SDA modelled with sda_o/sda_oe.
module i2c_target #(
    parameter [6:0] SLAVE_ADDR = 7'h42,
    parameter       REG_COUNT  = 4
) (
    input  wire clk,
    input  wire rst_n,
    input  wire scl_i,
    input  wire sda_i,
    output wire sda_o,
    output reg  sda_oe
);
    assign sda_o = 1'b0;

    localparam ST_IDLE     = 3'd0;
    localparam ST_ADDR     = 3'd1;
    localparam ST_ADDR_ACK = 3'd2;
    localparam ST_RX       = 3'd3;
    localparam ST_RX_ACK   = 3'd4;
    localparam ST_TX       = 3'd5;
    localparam ST_TX_ACK   = 3'd6;
    localparam ST_WAIT     = 3'd7;

    reg [7:0] regs [0:REG_COUNT-1];
    reg [1:0] ptr_q;
    reg [2:0] state_q;
    reg [7:0] shift_q;
    reg [3:0] bit_cnt_q;
    reg       rw_q;
    reg       first_byte_q;
    reg       acked_q;

    reg scl_s1, scl_s2, scl_prev;
    reg sda_s1, sda_s2, sda_prev;

    wire scl_rise  = scl_s2 & ~scl_prev;
    wire scl_fall  = ~scl_s2 & scl_prev;
    wire start_det = ~sda_s2 & sda_prev & scl_s2;
    wire stop_det  = sda_s2 & ~sda_prev & scl_s2;

    integer i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sda_oe       <= 1'b0;
            ptr_q        <= 2'd0;
            state_q      <= ST_IDLE;
            shift_q      <= 8'd0;
            bit_cnt_q    <= 4'd0;
            rw_q         <= 1'b0;
            first_byte_q <= 1'b0;
            acked_q      <= 1'b0;
            scl_s1 <= 1'b1; scl_s2 <= 1'b1; scl_prev <= 1'b1;
            sda_s1 <= 1'b1; sda_s2 <= 1'b1; sda_prev <= 1'b1;
            for (i = 0; i < REG_COUNT; i = i + 1)
                regs[i] <= 8'd0;
        end else begin
            scl_s1 <= scl_i;  scl_s2 <= scl_s1;  scl_prev <= scl_s2;
            sda_s1 <= sda_i;  sda_s2 <= sda_s1;  sda_prev <= sda_s2;

            if (start_det) begin
                state_q   <= ST_ADDR;
                bit_cnt_q <= 4'd0;
                shift_q   <= 8'd0;
                sda_oe    <= 1'b0;
            end else if (stop_det) begin
                state_q <= ST_IDLE;
                sda_oe  <= 1'b0;
            end else begin
                case (state_q)
                    ST_ADDR: begin
                        if (scl_rise) begin
                            shift_q   <= {shift_q[6:0], sda_s2};
                            bit_cnt_q <= bit_cnt_q + 4'd1;
                        end else if (scl_fall && bit_cnt_q == 4'd8) begin
                            if (shift_q[7:1] == SLAVE_ADDR) begin
                                rw_q    <= shift_q[0];
                                sda_oe  <= 1'b1;
                                state_q <= ST_ADDR_ACK;
                            end else begin
                                sda_oe  <= 1'b0;
                                state_q <= ST_WAIT;
                            end
                        end
                    end
                    ST_ADDR_ACK: begin
                        if (scl_fall) begin
                            bit_cnt_q <= 4'd0;
                            if (rw_q) begin
                                shift_q <= regs[ptr_q];
                                sda_oe  <= ~regs[ptr_q][7];
                                state_q <= ST_TX;
                            end else begin
                                sda_oe       <= 1'b0;
                                first_byte_q <= 1'b1;
                                state_q      <= ST_RX;
                            end
                        end
                    end
                    ST_RX: begin
                        if (scl_rise) begin
                            shift_q   <= {shift_q[6:0], sda_s2};
                            bit_cnt_q <= bit_cnt_q + 4'd1;
                        end else if (scl_fall && bit_cnt_q == 4'd8) begin
                            if (first_byte_q) begin
                                ptr_q        <= shift_q[1:0];
                                regs[shift_q[1:0]] <= shift_q;
                                first_byte_q <= 1'b0;
                            end else begin
                                regs[ptr_q] <= shift_q;
                                ptr_q       <= ptr_q + 2'd1;
                            end
                            sda_oe  <= 1'b1;
                            state_q <= ST_RX_ACK;
                        end
                    end
                    ST_RX_ACK: begin
                        if (scl_fall) begin
                            sda_oe    <= 1'b0;
                            bit_cnt_q <= 4'd0;
                            state_q   <= ST_RX;
                        end
                    end
                    ST_TX: begin
                        if (scl_rise) begin
                            bit_cnt_q <= bit_cnt_q + 4'd1;
                        end else if (scl_fall) begin
                            if (bit_cnt_q == 4'd8) begin
                                sda_oe  <= 1'b0;
                                state_q <= ST_TX_ACK;
                            end else begin
                                sda_oe <= ~shift_q[3'd7 - bit_cnt_q[2:0]];
                            end
                        end
                    end
                    ST_TX_ACK: begin
                        if (scl_rise) begin
                            acked_q <= ~sda_s2;
                        end else if (scl_fall) begin
                            bit_cnt_q <= 4'd0;
                            if (acked_q) begin
                                ptr_q   <= ptr_q + 2'd1;
                                shift_q <= regs[ptr_q + 2'd1];
                                sda_oe  <= ~regs[ptr_q + 2'd1][7];
                                state_q <= ST_TX;
                            end else begin
                                sda_oe  <= 1'b0;
                                state_q <= ST_WAIT;
                            end
                        end
                    end
                    default: begin
                        sda_oe <= 1'b0;
                    end
                endcase
            end
        end
    end
endmodule
