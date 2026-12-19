// Mutant m4_simultaneous_count_increments of arbiter_fifo (single-point mutation of gold RTL).
// arbiter_fifo: two-requester round-robin arbiter + 8-entry output FIFO.
// grant_o is combinational; a granted requester's byte (tagged with its
// source) is stored at the rising edge ending the grant cycle. Output is
// first-word fall-through.
module arbiter_fifo #(
    parameter DEPTH = 8,
    parameter DATA_WIDTH = 8
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire [1:0]            req_i,
    input  wire [DATA_WIDTH-1:0] data0_i,
    input  wire [DATA_WIDTH-1:0] data1_i,
    output wire [1:0]            grant_o,
    output wire                  out_valid_o,
    input  wire                  out_ready_i,
    output wire [DATA_WIDTH-1:0] out_data_o,
    output wire                  out_src_o,
    output wire                  full_o,
    output wire                  empty_o,
    output wire [3:0]            count_o
);
    localparam AW = 3;  // log2(DEPTH)

    reg [DATA_WIDTH:0] mem [0:DEPTH-1];  // {src, data}
    reg [AW-1:0] wr_ptr, rd_ptr;
    reg [3:0]    count_r;
    reg          prio_r;  // requester with priority on dual request

    assign count_o     = count_r;
    assign full_o      = (count_r == DEPTH[3:0]);
    assign empty_o     = (count_r == 4'd0);
    assign out_valid_o = !empty_o;
    assign out_data_o  = mem[rd_ptr][DATA_WIDTH-1:0];
    assign out_src_o   = empty_o ? 1'b0 : mem[rd_ptr][DATA_WIDTH];

    wire pop   = out_valid_o && out_ready_i;
    wire space = !full_o || pop;

    wire sel = req_i[prio_r] ? prio_r : ~prio_r;
    assign grant_o = (rst_n && space && (req_i != 2'b00))
                     ? (sel ? 2'b10 : 2'b01) : 2'b00;
    wire push = (grant_o != 2'b00);
    wire [DATA_WIDTH-1:0] push_data = sel ? data1_i : data0_i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr  <= {AW{1'b0}};
            rd_ptr  <= {AW{1'b0}};
            count_r <= 4'd0;
            prio_r  <= 1'b0;
        end else begin
            if (push) begin
                mem[wr_ptr] <= {sel, push_data};
                wr_ptr      <= wr_ptr + 1'b1;
                prio_r      <= ~sel;
            end
            if (pop)
                rd_ptr <= rd_ptr + 1'b1;
            case ({push, pop})
                2'b10:   count_r <= count_r + 4'd1;
                2'b01:   count_r <= count_r - 4'd1;
                2'b11:   count_r <= count_r + 4'd1;
                default: count_r <= count_r;
            endcase
        end
    end
endmodule
