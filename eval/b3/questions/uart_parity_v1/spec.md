---
schema_version: 1
spec_id: uart_parity_v1
module: uart_parity
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: tx_start_i, dir: in, width: 1}
  - {name: tx_data_i, dir: in, width: 8}
  - {name: tx_o, dir: out, width: 1}
  - {name: tx_busy_o, dir: out, width: 1}
  - {name: tx_done_o, dir: out, width: 1}
  - {name: rx_i, dir: in, width: 1}
  - {name: rx_data_o, dir: out, width: 8}
  - {name: rx_valid_o, dir: out, width: 1}
  - {name: parity_err_o, dir: out, width: 1}
  - {name: frame_err_o, dir: out, width: 1}
parameters: {CLKS_PER_BIT: 8}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low tx_o is 1, tx_busy_o, tx_done_o, rx_valid_o, parity_err_o and frame_err_o are 0 and rx_data_o is 0, and any frame in progress is abandoned
  latency: each transmitted or received bit lasts exactly CLKS_PER_BIT (8) clock cycles; tx_done_o pulses for one cycle on the edge that completes the stop bit, 11*CLKS_PER_BIT cycles after the accepting edge; rx_valid_o, parity_err_o or frame_err_o pulse for one cycle when the stop bit is sampled
  handshake: tx_start_i is a level sampled on rising edges and is accepted only while tx_busy_o is low, capturing tx_data_i at the accepting edge; tx_start_i sampled while busy is ignored and does not queue a frame; reception needs no handshake and rx_valid_o marks each correctly received byte
  overflow: there is no buffering; a byte offered while the transmitter is busy is dropped, and a received byte overwrites rx_data_o only when both its parity bit is correct and its stop bit is sampled high
  undefined_inputs: unknown (X/Z) input values are not specified; baud-rate tolerance beyond the nominal CLKS_PER_BIT cycles per bit is not specified; holding rx_i low after a framing error or as a break condition is not specified
behavior: |
  A simplified 8E1 UART: one start bit, eight data bits sent least
  significant bit first, one even-parity bit, one stop bit. The
  parity bit is chosen so that the total number of high bits among
  the eight data bits plus the parity bit is even. The transmitter
  and receiver are independent and may operate at the same time.
  Every bit lasts exactly 8 clock cycles (CLKS_PER_BIT).

  Transmitter: tx_o idles high. When tx_start_i is high at a rising
  edge while tx_busy_o is low, the frame is accepted: tx_data_i is
  captured, tx_busy_o goes high and tx_o goes low for the start bit
  as a result of that edge. The eight data bits follow, least
  significant bit first, then the even-parity bit, then a high stop
  bit, each lasting 8 cycles, so the whole frame lasts 88 cycles
  from the accepting edge. On the edge completing the stop bit,
  tx_busy_o goes low and tx_done_o pulses high for exactly one
  cycle, with tx_o back at idle high. tx_start_i sampled while
  tx_busy_o is high is ignored completely: the frame in progress,
  its data and its single done pulse are unaffected, and nothing
  is queued. A new frame can be accepted at a rising edge after
  tx_busy_o has gone low.

  Receiver: rx_i idles high. A low level sampled at a rising edge
  begins reception; the start bit is validated about half a bit
  time later, and if rx_i is high again by then the low pulse is
  treated as a glitch and ignored with no rx_valid_o,
  parity_err_o or frame_err_o pulse. Otherwise the eight data
  bits and then the parity bit are sampled near the centre of each
  nominal bit time, data least significant bit first. When the
  stop bit is sampled: if the stop bit is high and the received
  parity bit makes the data-plus-parity high-bit count even, the
  byte is delivered, rx_data_o takes the received value and
  rx_valid_o pulses high for exactly one cycle. If the parity
  check fails, parity_err_o pulses high for exactly one cycle
  instead, with no rx_valid_o pulse and rx_data_o keeping its
  previous value. If the stop bit is sampled low, frame_err_o
  pulses high for exactly one cycle, again with no rx_valid_o
  pulse and rx_data_o unchanged; when both the parity check fails
  and the stop bit is low, parity_err_o and frame_err_o pulse in
  the same cycle. rx_data_o otherwise holds the last correctly
  received byte.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately returns tx_o to idle high, clears tx_busy_o,
  tx_done_o, rx_valid_o, parity_err_o, frame_err_o and rx_data_o,
  and abandons any frame in progress, without waiting for a clock
  edge.
---
# uart_parity_v1

A simplified 8E1 UART: one start bit, eight data bits sent least
significant bit first, one even-parity bit, one stop bit. The
parity bit is chosen so that the total number of high bits among
the eight data bits plus the parity bit is even. The transmitter
and receiver are independent and may operate at the same time.
Every bit lasts exactly 8 clock cycles (CLKS_PER_BIT).

Transmitter: tx_o idles high. When tx_start_i is high at a rising
edge while tx_busy_o is low, the frame is accepted: tx_data_i is
captured, tx_busy_o goes high and tx_o goes low for the start bit
as a result of that edge. The eight data bits follow, least
significant bit first, then the even-parity bit, then a high stop
bit, each lasting 8 cycles, so the whole frame lasts 88 cycles
from the accepting edge. On the edge completing the stop bit,
tx_busy_o goes low and tx_done_o pulses high for exactly one
cycle, with tx_o back at idle high. tx_start_i sampled while
tx_busy_o is high is ignored completely: the frame in progress,
its data and its single done pulse are unaffected, and nothing
is queued. A new frame can be accepted at a rising edge after
tx_busy_o has gone low.

Receiver: rx_i idles high. A low level sampled at a rising edge
begins reception; the start bit is validated about half a bit
time later, and if rx_i is high again by then the low pulse is
treated as a glitch and ignored with no rx_valid_o,
parity_err_o or frame_err_o pulse. Otherwise the eight data
bits and then the parity bit are sampled near the centre of each
nominal bit time, data least significant bit first. When the
stop bit is sampled: if the stop bit is high and the received
parity bit makes the data-plus-parity high-bit count even, the
byte is delivered, rx_data_o takes the received value and
rx_valid_o pulses high for exactly one cycle. If the parity
check fails, parity_err_o pulses high for exactly one cycle
instead, with no rx_valid_o pulse and rx_data_o keeping its
previous value. If the stop bit is sampled low, frame_err_o
pulses high for exactly one cycle, again with no rx_valid_o
pulse and rx_data_o unchanged; when both the parity check fails
and the stop bit is low, parity_err_o and frame_err_o pulse in
the same cycle. rx_data_o otherwise holds the last correctly
received byte.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately returns tx_o to idle high, clears tx_busy_o,
tx_done_o, rx_valid_o, parity_err_o, frame_err_o and rx_data_o,
and abandons any frame in progress, without waiting for a clock
edge.
