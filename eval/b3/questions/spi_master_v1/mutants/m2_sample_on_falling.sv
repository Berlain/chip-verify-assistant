// SPI master, mode 0, 8-bit MSB first, programmable divider.
module spi_master #(
    parameter DATA_WIDTH = 8,
    parameter DIV_WIDTH  = 4
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       start_i,
    input  wire [DATA_WIDTH-1:0] tx_data_i,
    input  wire [DIV_WIDTH-1:0] div_i,
    input  wire       miso_i,
    output reg        busy_o,
    output reg        done_o,
    output reg  [DATA_WIDTH-1:0] rx_data_o,
    output reg        sck_o,
    output reg        mosi_o,
    output reg        cs_n_o
);
    reg [7:0] tx_q;
    reg [7:0] rx_q;
    reg [3:0] div_q;
    reg [3:0] phase_q;
    reg [4:0] step_q;

    wire phase_tick = (phase_q == div_q);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            busy_o    <= 1'b0;
            done_o    <= 1'b0;
            rx_data_o <= 8'd0;
            sck_o     <= 1'b0;
            mosi_o    <= 1'b0;
            cs_n_o    <= 1'b1;
            tx_q      <= 8'd0;
            rx_q      <= 8'd0;
            div_q     <= 4'd0;
            phase_q   <= 4'd0;
            step_q    <= 5'd0;
        end else begin
            done_o <= 1'b0;
            if (!busy_o && start_i) begin
                busy_o  <= 1'b1;
                cs_n_o  <= 1'b0;
                sck_o   <= 1'b0;
                mosi_o  <= tx_data_i[7];
                tx_q    <= tx_data_i;
                div_q   <= div_i;
                phase_q <= 4'd0;
                step_q  <= 5'd0;
            end else if (busy_o) begin
                if (phase_tick) begin
                    phase_q <= 4'd0;
                    step_q  <= step_q + 5'd1;
                    if (step_q == 5'd16) begin
                        busy_o    <= 1'b0;
                        done_o    <= 1'b1;
                        cs_n_o    <= 1'b1;
                        sck_o     <= 1'b0;
                        rx_data_o <= rx_q;
                    end else if (!step_q[0]) begin
                        sck_o <= 1'b1;
                        rx_q <= rx_q;
                    end else begin
                        sck_o <= 1'b0;
                        rx_q[3'd6 - step_q[3:1]] <= miso_i;
                        if (step_q != 5'd15)
                            mosi_o <= tx_q[3'd6 - step_q[3:1]];
                    end
                end else begin
                    phase_q <= phase_q + 4'd1;
                end
            end
        end
    end
endmodule
