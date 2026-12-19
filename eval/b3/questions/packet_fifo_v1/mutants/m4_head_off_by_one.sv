// Packet FIFO: 8 beats, valid/ready both sides, last sideband,
// backpressure when full without dropping data.
module packet_fifo #(
    parameter DEPTH      = 8,
    parameter DATA_WIDTH = 8
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       s_valid_i,
    output wire       s_ready_o,
    input  wire [DATA_WIDTH-1:0] s_data_i,
    input  wire       s_last_i,
    output wire       m_valid_o,
    input  wire       m_ready_i,
    output wire [DATA_WIDTH-1:0] m_data_o,
    output wire       m_last_o,
    output wire [3:0] count_o
);
    reg [DATA_WIDTH-1:0] mem [0:DEPTH-1];
    reg       last_mem [0:DEPTH-1];
    reg [2:0] wr_ptr_q;
    reg [2:0] rd_ptr_q;
    reg [3:0] count_q;

    wire push = s_valid_i & s_ready_o;
    wire pop  = m_valid_o & m_ready_i;

    assign m_valid_o = (count_q != 4'd0);
    assign s_ready_o = rst_n & ((count_q < DEPTH) | pop);
    assign m_data_o  = m_valid_o ? mem[rd_ptr_q + 3'd1] : 8'd0;
    assign m_last_o  = m_valid_o ? last_mem[rd_ptr_q + 3'd1] : 1'b0;
    assign count_o   = count_q;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr_q <= 3'd0;
            rd_ptr_q <= 3'd0;
            count_q  <= 4'd0;
        end else begin
            if (push) begin
                mem[wr_ptr_q]      <= s_data_i;
                last_mem[wr_ptr_q] <= s_last_i;
                wr_ptr_q           <= wr_ptr_q + 3'd1;
            end
            if (pop)
                rd_ptr_q <= rd_ptr_q + 3'd1;
            count_q <= count_q + {3'd0, push} - {3'd0, pop};
        end
    end
endmodule
