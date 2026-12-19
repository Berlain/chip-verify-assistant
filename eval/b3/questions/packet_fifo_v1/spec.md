---
schema_version: 1
spec_id: packet_fifo_v1
module: packet_fifo
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: s_valid_i, dir: in, width: 1}
  - {name: s_ready_o, dir: out, width: 1}
  - {name: s_data_i, dir: in, width: 8}
  - {name: s_last_i, dir: in, width: 1}
  - {name: m_valid_o, dir: out, width: 1}
  - {name: m_ready_i, dir: in, width: 1}
  - {name: m_data_o, dir: out, width: 8}
  - {name: m_last_o, dir: out, width: 1}
  - {name: count_o, dir: out, width: 4}
parameters: {DEPTH: 8, DATA_WIDTH: 8}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low count_o is 0, m_valid_o is 0, s_ready_o is 0, m_data_o is 0 and m_last_o is 0, and all stored beats are discarded; after release s_ready_o is high and the FIFO is empty
  latency: a beat accepted at a rising clk edge is stored at that edge and count_o reflects it in the following cycle; the head beat is presented on m_data_o and m_last_o with m_valid_o high in every cycle where count_o is nonzero, so a beat written into an empty FIFO is visible at the output in the cycle after it was accepted, and sustained throughput is one beat per cycle on each side
  handshake: an input beat transfers at a rising edge where s_valid_i and s_ready_o are both high and an output beat transfers at a rising edge where m_valid_o and m_ready_i are both high; s_ready_o is high exactly while count_o is below 8 or an output beat is transferring in the same cycle, m_valid_o is high exactly while count_o is nonzero, and m_data_o and m_last_o are held stable while m_valid_o is high and m_ready_i is low
  overflow: the FIFO holds 8 beats; when count_o is 8 and no output beat is transferring, s_ready_o is low and no input beat is accepted, so nothing is dropped or overwritten and the source must hold its beat until space frees; count_o never exceeds 8 and never underflows, and a beat is stored only in a cycle where it is accepted
  undefined_inputs: unknown (X/Z) input values are not specified; s_data_i and s_last_i are only sampled in a cycle where the input beat is accepted and are otherwise ignored; the source is assumed to hold s_valid_i and its payload stable until acceptance, and m_data_o and m_last_o are 0 while m_valid_o is low
behavior: |
  A packet FIFO holding up to 8 beats of 8-bit data, each beat
  carrying a last flag that marks packet boundaries. The input
  and output sides use valid/ready handshakes: a beat transfers
  at a rising clk edge where valid and ready are both high.
  Beats leave in the order they were accepted, each with the
  last flag it was accepted with, so packet boundaries are
  preserved exactly. The last flag is sideband only: beats of a
  packet may be read out before the rest of the packet has been
  written, and there is no packet-level atomicity.

  Occupancy: count_o is the number of stored beats, from 0 to 8.
  It increments in the cycle after an input beat is accepted
  with no output transfer, decrements in the cycle after an
  output beat transfers with no input acceptance, and is
  unchanged when both or neither transfer in the same cycle.

  Output side: m_valid_o is high exactly while count_o is
  nonzero. While m_valid_o is high, m_data_o and m_last_o
  present the oldest stored beat, and they are held stable for
  as long as m_ready_i stays low, even while more beats are
  being written. A beat accepted into an empty FIFO appears at
  the output in the following cycle. While m_valid_o is low,
  m_data_o and m_last_o are 0.

  Input side and backpressure: s_ready_o is high exactly while
  count_o is below 8, or while count_o is 8 and an output beat
  is transferring in the same cycle, in which case an input
  beat is accepted in that same cycle and count_o stays 8.
  When the FIFO is full and no output beat is transferring,
  s_ready_o is low, no input beat is accepted, and stored beats
  are never dropped or overwritten; the source holds its beat
  and it is accepted in the first later cycle where s_ready_o
  is high. A beat is stored only in a cycle where s_valid_i and
  s_ready_o are both high at the rising edge.

  Reset: rst_n is asynchronous and active low. Asserting it at
  any time immediately sets count_o to 0, m_valid_o and
  s_ready_o low, and m_data_o and m_last_o to 0, and discards
  all stored beats, without waiting for a clk edge. After reset
  is released the FIFO is empty with s_ready_o high.
---
# packet_fifo_v1

A packet FIFO holding up to 8 beats of 8-bit data, each beat
carrying a last flag that marks packet boundaries. The input
and output sides use valid/ready handshakes: a beat transfers
at a rising clk edge where valid and ready are both high.
Beats leave in the order they were accepted, each with the
last flag it was accepted with, so packet boundaries are
preserved exactly. The last flag is sideband only: beats of a
packet may be read out before the rest of the packet has been
written, and there is no packet-level atomicity.

Occupancy: count_o is the number of stored beats, from 0 to 8.
It increments in the cycle after an input beat is accepted
with no output transfer, decrements in the cycle after an
output beat transfers with no input acceptance, and is
unchanged when both or neither transfer in the same cycle.

Output side: m_valid_o is high exactly while count_o is
nonzero. While m_valid_o is high, m_data_o and m_last_o
present the oldest stored beat, and they are held stable for
as long as m_ready_i stays low, even while more beats are
being written. A beat accepted into an empty FIFO appears at
the output in the following cycle. While m_valid_o is low,
m_data_o and m_last_o are 0.

Input side and backpressure: s_ready_o is high exactly while
count_o is below 8, or while count_o is 8 and an output beat
is transferring in the same cycle, in which case an input
beat is accepted in that same cycle and count_o stays 8.
When the FIFO is full and no output beat is transferring,
s_ready_o is low, no input beat is accepted, and stored beats
are never dropped or overwritten; the source holds its beat
and it is accepted in the first later cycle where s_ready_o
is high. A beat is stored only in a cycle where s_valid_i and
s_ready_o are both high at the rising edge.

Reset: rst_n is asynchronous and active low. Asserting it at
any time immediately sets count_o to 0, m_valid_o and
s_ready_o low, and m_data_o and m_last_o to 0, and discards
all stored beats, without waiting for a clk edge. After reset
is released the FIFO is empty with s_ready_o high.
