// Mutant m2_high_off_by_one of pwm_capture (single-point mutation of gold RTL).
// pwm_capture: measures PWM period and high width in clock cycles.
// Register map: 0 CTRL (en/irq_en/clear), 1 STATUS (done/overflow/
// capturing), 2 PERIOD, 3 HIGH, 4 LIMIT. See spec pwm_capture_v1.
module pwm_capture #(
    parameter COUNT_WIDTH = 16
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        pwm_i,
    input  wire        reg_valid_i,
    output wire        reg_ready_o,
    input  wire        reg_write_i,
    input  wire [2:0]  reg_addr_i,
    input  wire [15:0] reg_wdata_i,
    output reg  [15:0] reg_rdata_o,
    output wire        irq_o
);
    reg        enable_r, irq_en_r;
    reg        done_r, overflow_r, capturing_r;
    reg [COUNT_WIDTH-1:0] period_r, high_r, limit_r;
    reg [COUNT_WIDTH-1:0] period_cnt, high_cnt;
    reg        pwm_prev;

    assign reg_ready_o = rst_n;
    assign irq_o = irq_en_r && (done_r || overflow_r);

    wire [15:0] limit_eff = (limit_r < 16'd2) ? 16'd2 : limit_r;
    wire pwm_rising = pwm_i && !pwm_prev;
    wire reg_wr_fire = reg_valid_i && reg_ready_o && reg_write_i;

    always @* begin
        case (reg_addr_i)
            3'd0:    reg_rdata_o = {14'b0, irq_en_r, enable_r};
            3'd1:    reg_rdata_o = {13'b0, capturing_r, overflow_r, done_r};
            3'd2:    reg_rdata_o = period_r;
            3'd3:    reg_rdata_o = high_r;
            3'd4:    reg_rdata_o = limit_r;
            default: reg_rdata_o = 16'h0000;
        endcase
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            enable_r    <= 1'b0;
            irq_en_r    <= 1'b0;
            done_r      <= 1'b0;
            overflow_r  <= 1'b0;
            capturing_r <= 1'b0;
            period_r    <= 16'd0;
            high_r      <= 16'd0;
            limit_r     <= 16'hFFFF;
            period_cnt  <= 16'd0;
            high_cnt    <= 16'd0;
            pwm_prev    <= 1'b0;
        end else begin
            pwm_prev <= pwm_i;
            // Measurement, governed by the enable value before any
            // register write accepted at this same edge.
            if (!enable_r) begin
                capturing_r <= 1'b0;
                period_cnt  <= 16'd0;
                high_cnt    <= 16'd0;
            end else if (pwm_rising) begin
                if (capturing_r) begin
                    period_r <= period_cnt + 16'd1;
                    high_r   <= high_cnt + 16'd1;
                    done_r   <= 1'b1;
                end
                capturing_r <= 1'b1;
                period_cnt  <= 16'd0;
                high_cnt    <= 16'd1;
            end else if (capturing_r) begin
                if (period_cnt == limit_eff - 16'd1) begin
                    overflow_r  <= 1'b1;
                    capturing_r <= 1'b0;
                    period_cnt  <= 16'd0;
                    high_cnt    <= 16'd0;
                end else begin
                    period_cnt <= period_cnt + 16'd1;
                    if (pwm_i)
                        high_cnt <= high_cnt + 16'd1;
                end
            end
            // Register writes; flag clear wins over a same-edge set.
            if (reg_wr_fire) begin
                case (reg_addr_i)
                    3'd0: begin
                        enable_r <= reg_wdata_i[0];
                        irq_en_r <= reg_wdata_i[1];
                        if (reg_wdata_i[2]) begin
                            done_r     <= 1'b0;
                            overflow_r <= 1'b0;
                        end
                    end
                    3'd4:    limit_r <= reg_wdata_i;
                    default: begin end
                endcase
            end
        end
    end
endmodule
