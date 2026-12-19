---
schema_version: 1
spec_id: crc_packet_parser_v1
module: crc_packet_parser
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: in_valid_i, dir: in, width: 1}
  - {name: in_ready_o, dir: out, width: 1}
  - {name: in_data_i, dir: in, width: 8}
  - {name: out_valid_o, dir: out, width: 1}
  - {name: out_ready_i, dir: in, width: 1}
  - {name: out_data_o, dir: out, width: 8}
  - {name: out_last_o, dir: out, width: 1}
  - {name: pkt_ok_o, dir: out, width: 1}
  - {name: pkt_err_o, dir: out, width: 1}
  - {name: err_count_o, dir: out, width: 8}
  - {name: drop_count_o, dir: out, width: 8}
parameters: {MAX_PAYLOAD: 16, SYNC_BYTE: 165}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low in_ready_o is 1, out_valid_o, out_last_o, pkt_ok_o and pkt_err_o are 0, both counters are 0, and any partially received or partially output packet is abandoned
  latency: input bytes are accepted on rising edges where in_valid_i and in_ready_o are both high; pkt_ok_o or pkt_err_o pulses for exactly one cycle in the cycle immediately following the rising edge that accepts the CRC byte; for a good packet out_valid_o is high in that same cycle presenting the first payload byte
  handshake: in_ready_o is high whenever the parser is receiving (hunting, or expecting length, payload or CRC) and low while a received packet is being output; an input byte presented while in_ready_o is low is not accepted and must be held by the sender; on the output side out_data_o and out_last_o stay stable while out_valid_o is high and out_ready_i is low, and each rising edge with out_valid_o and out_ready_i both high consumes one payload byte
  overflow: a length byte of 0 or greater than MAX_PAYLOAD (16) drops the packet immediately at the edge accepting the length byte, increments drop_count_o by one and returns to hunting for a sync byte, with no pkt_ok_o or pkt_err_o pulse and no output; err_count_o and drop_count_o wrap modulo 256
  undefined_inputs: unknown (X/Z) input values are not specified; in_data_i is only sampled on an accepted input byte; out_ready_i may toggle freely
behavior: |
  A packet parser for frames of the form: one sync byte 0xA5, one
  length byte N, N payload bytes, and one CRC-8 byte. N must satisfy
  1 <= N <= 16 (MAX_PAYLOAD). The CRC is CRC-8 with polynomial 0x07
  (x^8 + x^2 + x + 1), initial value 0x00, no input or output
  reflection and no final XOR, computed over the length byte followed
  by the payload bytes; the sync byte is not included. Each byte is
  processed most-significant bit first.

  Hunting: while hunting, accepted bytes other than 0xA5 are discarded
  silently. An accepted 0xA5 starts a frame and the next accepted byte
  is the length. The length byte is consumed as a length even if its
  value is 0xA5. Gaps with in_valid_i low may occur between any bytes
  of a frame without affecting it.

  Length check: if the length byte is 0 or greater than 16, the packet
  is dropped at that point: drop_count_o increments by one, no output
  is produced, neither pkt_ok_o nor pkt_err_o pulses, and the parser
  returns to hunting, so following bytes are treated as hunt bytes
  until the next 0xA5.

  CRC check: after N payload bytes, the next accepted byte is compared
  against the CRC computed over the length byte and payload. On a
  match, pkt_ok_o pulses high for exactly one cycle starting in the
  cycle after the CRC byte is accepted, and the payload is output on
  the output stream starting in that same cycle: out_valid_o is high,
  payload bytes appear in received order, out_last_o is high exactly
  while the final payload byte is presented, and bytes are consumed
  one per rising edge where out_ready_i is high. While the packet is
  being output in_ready_o is low. After the final byte is consumed,
  out_valid_o and out_last_o go low, in_ready_o goes high again and
  the parser hunts for the next sync byte.

  On a CRC mismatch the whole packet is discarded: pkt_err_o pulses
  high for exactly one cycle starting in the cycle after the CRC byte
  is accepted, err_count_o increments by one, no payload byte is
  output (out_valid_o stays low), in_ready_o stays high, and the
  parser returns to hunting.

  Counters: err_count_o counts CRC-mismatch packets only and
  drop_count_o counts invalid-length packets only; both wrap modulo
  256 and are cleared only by reset.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately abandons any partial frame or pending output,
  clears both counters and both pulses, drives out_valid_o low and
  in_ready_o high, without waiting for a clock edge.
---
# crc_packet_parser_v1

A packet parser for frames of the form: one sync byte 0xA5, one
length byte N, N payload bytes, and one CRC-8 byte. N must satisfy
1 <= N <= 16 (MAX_PAYLOAD). The CRC is CRC-8 with polynomial 0x07
(x^8 + x^2 + x + 1), initial value 0x00, no input or output
reflection and no final XOR, computed over the length byte followed
by the payload bytes; the sync byte is not included. Each byte is
processed most-significant bit first.

Hunting: while hunting, accepted bytes other than 0xA5 are discarded
silently. An accepted 0xA5 starts a frame and the next accepted byte
is the length. The length byte is consumed as a length even if its
value is 0xA5. Gaps with in_valid_i low may occur between any bytes
of a frame without affecting it.

Length check: if the length byte is 0 or greater than 16, the packet
is dropped at that point: drop_count_o increments by one, no output
is produced, neither pkt_ok_o nor pkt_err_o pulses, and the parser
returns to hunting, so following bytes are treated as hunt bytes
until the next 0xA5.

CRC check: after N payload bytes, the next accepted byte is compared
against the CRC computed over the length byte and payload. On a
match, pkt_ok_o pulses high for exactly one cycle starting in the
cycle after the CRC byte is accepted, and the payload is output on
the output stream starting in that same cycle: out_valid_o is high,
payload bytes appear in received order, out_last_o is high exactly
while the final payload byte is presented, and bytes are consumed
one per rising edge where out_ready_i is high. While the packet is
being output in_ready_o is low. After the final byte is consumed,
out_valid_o and out_last_o go low, in_ready_o goes high again and
the parser hunts for the next sync byte.

On a CRC mismatch the whole packet is discarded: pkt_err_o pulses
high for exactly one cycle starting in the cycle after the CRC byte
is accepted, err_count_o increments by one, no payload byte is
output (out_valid_o stays low), in_ready_o stays high, and the
parser returns to hunting.

Counters: err_count_o counts CRC-mismatch packets only and
drop_count_o counts invalid-length packets only; both wrap modulo
256 and are cleared only by reset.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately abandons any partial frame or pending output,
clears both counters and both pulses, drives out_valid_o low and
in_ready_o high, without waiting for a clock edge.
