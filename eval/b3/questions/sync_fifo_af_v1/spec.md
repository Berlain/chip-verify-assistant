---
schema_version: 1
spec_id: sync_fifo_af_v1
module: sync_fifo_af
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: wr_en_i, dir: in, width: 1}
  - {name: din_i, dir: in, width: 8}
  - {name: rd_en_i, dir: in, width: 1}
  - {name: flag_clear_i, dir: in, width: 1}
  - {name: dout_o, dir: out, width: 8}
  - {name: full_o, dir: out, width: 1}
  - {name: empty_o, dir: out, width: 1}
  - {name: almost_full_o, dir: out, width: 1}
  - {name: almost_empty_o, dir: out, width: 1}
  - {name: count_o, dir: out, width: 4}
  - {name: overflow_o, dir: out, width: 1}
  - {name: underflow_o, dir: out, width: 1}
parameters: {DEPTH: 8, DATA_WIDTH: 8, ALMOST_FULL_LEVEL: 6, ALMOST_EMPTY_LEVEL: 2}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low count_o is 0, empty_o and almost_empty_o are 1, full_o and almost_full_o are 0, dout_o is 0 and overflow_o and underflow_o are 0, and any stored data is discarded
  latency: a read accepted at a rising edge updates dout_o as a result of that edge; dout_o then holds until the next accepted read or reset; full_o, empty_o, almost_full_o, almost_empty_o and count_o reflect the occupancy after each rising edge
  handshake: none; wr_en_i and rd_en_i are level inputs sampled each rising edge; a write is accepted when wr_en_i is high and the FIFO is not full, or when a read is accepted in the same cycle; a read is accepted when rd_en_i is high and the FIFO is not empty; the almost flags never block a read or a write
  overflow: a write attempted while full with no accepted read in the same cycle drops the data and sets the sticky overflow_o; a read attempted while empty sets the sticky underflow_o and changes neither count_o nor dout_o; flag_clear_i sampled high clears both flags and wins over a flag being raised in the same cycle, without affecting whether the operation itself is accepted
  undefined_inputs: unknown (X/Z) input values are not specified; din_i is only sampled when a write is accepted
behavior: |
  A synchronous first-in first-out buffer holding up to 8 words of
  8 bits each, in a single clock domain, with occupancy threshold
  flags. Data written first is read back first, across any number
  of fill and drain rounds.

  Occupancy and threshold flags: count_o is the number of stored
  words, from 0 to 8. empty_o is high exactly while count_o is 0
  and full_o is high exactly while count_o is 8. almost_full_o is
  high exactly while count_o is at least ALMOST_FULL_LEVEL (6),
  including at full, and almost_empty_o is high exactly while
  count_o is at most ALMOST_EMPTY_LEVEL (2), including at empty.
  The two almost flags are pure occupancy levels: they follow
  count_o in both directions as words are written and read, they
  can both be low at intermediate occupancy, and they never block
  or alter a read or a write. An accepted write alone raises the
  occupancy by one, an accepted read alone lowers it by one, and
  a simultaneous accepted read and write leaves it unchanged.

  Reads and writes: wr_en_i and rd_en_i are sampled at each rising
  edge. A read is accepted when rd_en_i is high and the buffer is
  not empty; the oldest word then appears on dout_o as a result of
  that edge and dout_o holds that value until the next accepted
  read. A write is accepted when wr_en_i is high and either the
  buffer is not full or a read is accepted in the same cycle, so a
  simultaneous read and write at full occupancy accepts both,
  keeps the occupancy at 8, and appends the new word behind all
  previously stored words. A simultaneous read and write while
  empty accepts the write only: the occupancy becomes 1, dout_o is
  unchanged, and the rejected read raises underflow_o.

  Error flags: overflow_o is set when a write is attempted while
  full with no accepted read in the same cycle; the offered data
  is dropped and the stored words and occupancy are unchanged.
  underflow_o is set when a read is attempted while empty. Both
  flags are sticky across later cycles until flag_clear_i is
  sampled high at a rising edge, which clears both; a clear in the
  same cycle as a flag would be raised wins and the flag stays
  low, while the write or read itself is still accepted or
  rejected by the rules above.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately empties the buffer, forces count_o and dout_o
  to 0 and clears both error flags, without waiting for a clock
  edge.
---
# sync_fifo_af_v1

A synchronous first-in first-out buffer holding up to 8 words of
8 bits each, in a single clock domain, with occupancy threshold
flags. Data written first is read back first, across any number
of fill and drain rounds.

Occupancy and threshold flags: count_o is the number of stored
words, from 0 to 8. empty_o is high exactly while count_o is 0
and full_o is high exactly while count_o is 8. almost_full_o is
high exactly while count_o is at least ALMOST_FULL_LEVEL (6),
including at full, and almost_empty_o is high exactly while
count_o is at most ALMOST_EMPTY_LEVEL (2), including at empty.
The two almost flags are pure occupancy levels: they follow
count_o in both directions as words are written and read, they
can both be low at intermediate occupancy, and they never block
or alter a read or a write. An accepted write alone raises the
occupancy by one, an accepted read alone lowers it by one, and
a simultaneous accepted read and write leaves it unchanged.

Reads and writes: wr_en_i and rd_en_i are sampled at each rising
edge. A read is accepted when rd_en_i is high and the buffer is
not empty; the oldest word then appears on dout_o as a result of
that edge and dout_o holds that value until the next accepted
read. A write is accepted when wr_en_i is high and either the
buffer is not full or a read is accepted in the same cycle, so a
simultaneous read and write at full occupancy accepts both,
keeps the occupancy at 8, and appends the new word behind all
previously stored words. A simultaneous read and write while
empty accepts the write only: the occupancy becomes 1, dout_o is
unchanged, and the rejected read raises underflow_o.

Error flags: overflow_o is set when a write is attempted while
full with no accepted read in the same cycle; the offered data
is dropped and the stored words and occupancy are unchanged.
underflow_o is set when a read is attempted while empty. Both
flags are sticky across later cycles until flag_clear_i is
sampled high at a rising edge, which clears both; a clear in the
same cycle as a flag would be raised wins and the flag stays
low, while the write or read itself is still accepted or
rejected by the rules above.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately empties the buffer, forces count_o and dout_o
to 0 and clears both error flags, without waiting for a clock
edge.
