`timescale 1ns / 1ps
// uart_parity -- mutant m3_tx_parity_bit_skipped of gold RTL for uart_parity_v1 (B3d L1 control set).
// Simplified 8E1: start, 8 data LSB first, even parity, stop.
module uart_parity #(
    parameter int CLKS_PER_BIT = 8
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_start_i,
    input  logic [7:0] tx_data_i,
    output logic       tx_o,
    output logic       tx_busy_o,
    output logic       tx_done_o,
    input  logic       rx_i,
    output logic [7:0] rx_data_o,
    output logic       rx_valid_o,
    output logic       parity_err_o,
    output logic       frame_err_o
);
  localparam int CNT_W = $clog2(CLKS_PER_BIT + 1);
  typedef enum logic [2:0] {TX_IDLE, TX_START, TX_DATA, TX_PARITY, TX_STOP} tx_state_t;
  typedef enum logic [2:0] {RX_IDLE, RX_START, RX_DATA, RX_PARITY, RX_STOP} rx_state_t;

  tx_state_t        tx_state;
  logic [7:0]       tx_shift;
  logic             tx_parity_bit;
  logic [CNT_W-1:0] tx_bit_cnt;
  logic [2:0]       tx_bit_idx;
  logic             tx_bit_done;

  assign tx_bit_done = (tx_bit_cnt == CNT_W'(CLKS_PER_BIT - 1));

  always_comb begin
    case (tx_state)
      TX_START:  tx_o = 1'b0;
      TX_DATA:   tx_o = tx_shift[0];
      TX_PARITY: tx_o = tx_parity_bit;
      TX_STOP:   tx_o = 1'b1;
      default:   tx_o = 1'b1;
    endcase
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      tx_state      <= TX_IDLE;
      tx_shift      <= 8'h00;
      tx_parity_bit <= 1'b0;
      tx_bit_cnt    <= '0;
      tx_bit_idx    <= 3'd0;
      tx_busy_o     <= 1'b0;
      tx_done_o     <= 1'b0;
    end else begin
      tx_done_o <= 1'b0;
      case (tx_state)
        TX_IDLE: begin
          tx_busy_o <= 1'b0;
          if (tx_start_i) begin
            tx_shift      <= tx_data_i;
            tx_parity_bit <= ^tx_data_i;
            tx_bit_cnt    <= '0;
            tx_bit_idx    <= 3'd0;
            tx_busy_o     <= 1'b1;
            tx_state      <= TX_START;
          end
        end
        TX_START: begin
          if (tx_bit_done) begin
            tx_bit_cnt <= '0;
            tx_state   <= TX_DATA;
          end else begin
            tx_bit_cnt <= tx_bit_cnt + 1'b1;
          end
        end
        TX_DATA: begin
          if (tx_bit_done) begin
            tx_bit_cnt <= '0;
            if (tx_bit_idx == 3'd7) begin
              tx_state <= TX_STOP;
            end else begin
              tx_bit_idx <= tx_bit_idx + 3'd1;
              tx_shift   <= {1'b0, tx_shift[7:1]};
            end
          end else begin
            tx_bit_cnt <= tx_bit_cnt + 1'b1;
          end
        end
        TX_PARITY: begin
          if (tx_bit_done) begin
            tx_bit_cnt <= '0;
            tx_state   <= TX_STOP;
          end else begin
            tx_bit_cnt <= tx_bit_cnt + 1'b1;
          end
        end
        TX_STOP: begin
          if (tx_bit_done) begin
            tx_bit_cnt <= '0;
            tx_busy_o  <= 1'b0;
            tx_done_o  <= 1'b1;
            tx_state   <= TX_IDLE;
          end else begin
            tx_bit_cnt <= tx_bit_cnt + 1'b1;
          end
        end
        default: tx_state <= TX_IDLE;
      endcase
    end
  end

  rx_state_t        rx_state;
  logic [7:0]       rx_shift;
  logic             rx_parity_bit;
  logic             rx_parity_ok;
  logic [CNT_W-1:0] rx_bit_cnt;
  logic [2:0]       rx_bit_idx;
  logic             rx_bit_done;

  assign rx_bit_done  = (rx_bit_cnt == CNT_W'(CLKS_PER_BIT - 1));
  assign rx_parity_ok = (rx_parity_bit == ^rx_shift);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rx_state     <= RX_IDLE;
      rx_shift     <= 8'h00;
      rx_parity_bit <= 1'b0;
      rx_bit_cnt   <= '0;
      rx_bit_idx   <= 3'd0;
      rx_data_o    <= 8'h00;
      rx_valid_o   <= 1'b0;
      parity_err_o <= 1'b0;
      frame_err_o  <= 1'b0;
    end else begin
      rx_valid_o   <= 1'b0;
      parity_err_o <= 1'b0;
      frame_err_o  <= 1'b0;
      case (rx_state)
        RX_IDLE: begin
          if (!rx_i) begin
            rx_bit_cnt <= '0;
            rx_state   <= RX_START;
          end
        end
        RX_START: begin
          if (rx_bit_cnt == CNT_W'((CLKS_PER_BIT / 2) - 1)) begin
            rx_bit_cnt <= '0;
            if (rx_i == 1'b1) begin
              rx_state <= RX_IDLE;
            end else begin
              rx_bit_idx <= 3'd0;
              rx_state   <= RX_DATA;
            end
          end else begin
            rx_bit_cnt <= rx_bit_cnt + 1'b1;
          end
        end
        RX_DATA: begin
          if (rx_bit_done) begin
            rx_bit_cnt <= '0;
            rx_shift <= {rx_i, rx_shift[7:1]};
            if (rx_bit_idx == 3'd7) begin
              rx_state <= RX_PARITY;
            end else begin
              rx_bit_idx <= rx_bit_idx + 3'd1;
            end
          end else begin
            rx_bit_cnt <= rx_bit_cnt + 1'b1;
          end
        end
        RX_PARITY: begin
          if (rx_bit_done) begin
            rx_bit_cnt    <= '0;
            rx_parity_bit <= rx_i;
            rx_state      <= RX_STOP;
          end else begin
            rx_bit_cnt <= rx_bit_cnt + 1'b1;
          end
        end
        RX_STOP: begin
          if (rx_bit_done) begin
            rx_bit_cnt <= '0;
            if (rx_i == 1'b1 && rx_parity_ok) begin
              rx_data_o  <= rx_shift;
              rx_valid_o <= 1'b1;
            end else begin
              if (!rx_parity_ok) parity_err_o <= 1'b1;
              if (rx_i == 1'b0) frame_err_o <= 1'b1;
            end
            rx_state <= RX_IDLE;
          end else begin
            rx_bit_cnt <= rx_bit_cnt + 1'b1;
          end
        end
        default: rx_state <= RX_IDLE;
      endcase
    end
  end
endmodule
