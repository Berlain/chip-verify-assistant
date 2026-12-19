// Mutant m3_len_limit_off_by_one of crc_packet_parser (single-point mutation of gold RTL).
// crc_packet_parser: sync/length/payload/CRC-8 packet parser.
// Frame: 0xA5, N (1..16), N payload bytes, CRC-8 (poly 0x07, init 0x00)
// over the length byte and payload. Good packets are buffered and then
// streamed out; CRC errors and invalid lengths are dropped and counted.
module crc_packet_parser #(
    parameter MAX_PAYLOAD = 16,
    parameter [7:0] SYNC_BYTE = 8'hA5
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       in_valid_i,
    output wire       in_ready_o,
    input  wire [7:0] in_data_i,
    output wire       out_valid_o,
    input  wire       out_ready_i,
    output wire [7:0] out_data_o,
    output wire       out_last_o,
    output reg        pkt_ok_o,
    output reg        pkt_err_o,
    output reg  [7:0] err_count_o,
    output reg  [7:0] drop_count_o
);
    localparam [2:0] S_HUNT    = 3'd0;
    localparam [2:0] S_LEN     = 3'd1;
    localparam [2:0] S_PAYLOAD = 3'd2;
    localparam [2:0] S_CRC     = 3'd3;
    localparam [2:0] S_OUTPUT  = 3'd4;

    reg [2:0] state;
    reg [7:0] buf_mem [0:MAX_PAYLOAD-1];
    reg [4:0] len_r;
    reg [4:0] idx_r;
    reg [7:0] crc_r;

    function automatic [7:0] crc8_next;
        input [7:0] crc_in;
        input [7:0] data_in;
        reg [7:0] c;
        integer i;
        begin
            c = crc_in ^ data_in;
            for (i = 0; i < 8; i = i + 1)
                c = c[7] ? ((c << 1) ^ 8'h07) : (c << 1);
            crc8_next = c;
        end
    endfunction

    assign in_ready_o  = (state != S_OUTPUT);
    assign out_valid_o = (state == S_OUTPUT);
    assign out_data_o  = buf_mem[idx_r[3:0]];
    assign out_last_o  = (state == S_OUTPUT) && (idx_r == len_r - 5'd1);

    wire in_fire = in_valid_i && in_ready_o;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state        <= S_HUNT;
            len_r        <= 5'd0;
            idx_r        <= 5'd0;
            crc_r        <= 8'h00;
            pkt_ok_o     <= 1'b0;
            pkt_err_o    <= 1'b0;
            err_count_o  <= 8'd0;
            drop_count_o <= 8'd0;
        end else begin
            pkt_ok_o  <= 1'b0;
            pkt_err_o <= 1'b0;
            case (state)
                S_HUNT: begin
                    if (in_fire && in_data_i == SYNC_BYTE)
                        state <= S_LEN;
                end
                S_LEN: begin
                    if (in_fire) begin
                        if (in_data_i == 8'd0 ||
                            in_data_i > (MAX_PAYLOAD[7:0] + 8'd1)) begin
                            drop_count_o <= drop_count_o + 8'd1;
                            state <= S_HUNT;
                        end else begin
                            len_r <= in_data_i[4:0];
                            idx_r <= 5'd0;
                            crc_r <= crc8_next(8'h00, in_data_i);
                            state <= S_PAYLOAD;
                        end
                    end
                end
                S_PAYLOAD: begin
                    if (in_fire) begin
                        buf_mem[idx_r[3:0]] <= in_data_i;
                        crc_r <= crc8_next(crc_r, in_data_i);
                        if (idx_r == len_r - 5'd1) begin
                            idx_r <= 5'd0;
                            state <= S_CRC;
                        end else begin
                            idx_r <= idx_r + 5'd1;
                        end
                    end
                end
                S_CRC: begin
                    if (in_fire) begin
                        idx_r <= 5'd0;
                        if (in_data_i == crc_r) begin
                            pkt_ok_o <= 1'b1;
                            state <= S_OUTPUT;
                        end else begin
                            pkt_err_o   <= 1'b1;
                            err_count_o <= err_count_o + 8'd1;
                            state <= S_HUNT;
                        end
                    end
                end
                S_OUTPUT: begin
                    if (out_ready_i) begin
                        if (idx_r == len_r - 5'd1) begin
                            idx_r <= 5'd0;
                            state <= S_HUNT;
                        end else begin
                            idx_r <= idx_r + 5'd1;
                        end
                    end
                end
                default: state <= S_HUNT;
            endcase
        end
    end
endmodule
