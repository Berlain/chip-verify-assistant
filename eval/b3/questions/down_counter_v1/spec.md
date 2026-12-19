---
schema_version: 1
spec_id: down_counter_v1
module: down_counter
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: en_i, dir: in, width: 1}
  - {name: prescale_i, dir: in, width: 4}
  - {name: load_i, dir: in, width: 1}
  - {name: load_data_i, dir: in, width: 8}
  - {name: zero_clear_i, dir: in, width: 1}
  - {name: count_o, dir: out, width: 8}
  - {name: zero_o, dir: out, width: 1}
  - {name: zero_flag_o, dir: out, width: 1}
  - {name: borrow_o, dir: out, width: 1}
parameters: {COUNT_WIDTH: 8, PRESCALE_WIDTH: 4}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low count_o is 0, zero_o is 1, zero_flag_o and borrow_o are 0 and the prescale phase restarts, so after release the first decrement needs a full prescale interval of enabled cycles
  latency: all inputs are sampled on the rising edge of clk and count_o, zero_flag_o and borrow_o change only as a result of a rising edge or reset assertion; zero_o is a level that is high exactly while count_o is 0; borrow_o pulses high for exactly one cycle on the edge where a decrement wraps count_o from 0 to all ones
  handshake: none; en_i, load_i and zero_clear_i are level inputs sampled each rising edge, and load_i wins over en_i in the same cycle
  overflow: decrementing from 0 wraps count_o to 255 modulo 256 and pulses borrow_o for one cycle; a decrement that lands count_o on 0 sets the sticky zero_flag_o, while loading 0 does not set it; zero_clear_i sampled high clears zero_flag_o and wins over a decrement landing on 0 in the same cycle
  undefined_inputs: unknown (X/Z) input values are not specified; changing prescale_i in the middle of a prescale interval is not specified, so prescale_i is held stable while enabled; load_data_i is only sampled when load_i is high
behavior: |
  An 8-bit programmable-prescale down counter with load, a sticky
  zero flag and a borrow pulse on wrap.

  Counting: while en_i is high at rising clock edges, count_o
  decrements by one once every prescale_i+1 enabled cycles. With
  prescale_i equal to 0 the count decrements on every enabled cycle;
  with prescale_i equal to 2 it decrements on every third enabled
  cycle. The first decrement after reset release, after a load, or
  after the previous decrement needs the full prescale_i+1 enabled
  cycles. While en_i is low, count_o holds and the prescale phase is
  preserved, so counting resumes where it left off when en_i goes
  high again.

  Load: when load_i is high at a rising edge, count_o takes
  load_data_i at that edge, regardless of en_i, and the prescale
  phase restarts. Load works while en_i is low. A load does not by
  itself set or clear zero_flag_o, even when the loaded value is 0,
  except that zero_clear_i high in the same cycle as the load clears
  zero_flag_o. A load never pulses borrow_o.

  Zero and borrow: zero_o is high exactly while count_o equals 0,
  independent of en_i and prescale_i. When a decrement event moves
  count_o from 1 to 0, zero_flag_o is set and stays high across
  disabled cycles, loads and later decrements until zero_clear_i is
  sampled high at a rising edge; a clear in the same cycle as a
  decrement landing on 0 wins, leaving zero_flag_o low. Sitting at 0
  with a nonzero prescale does not wrap or pulse borrow_o until the
  next decrement event. That event wraps count_o to 255 and pulses
  borrow_o high for exactly one cycle; borrow_o is low at all other
  times, including while count_o sits at 0.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately forces count_o to 0, zero_flag_o and borrow_o to
  0, without waiting for a clock edge, and restarts the prescale
  phase.
---
# down_counter_v1

An 8-bit programmable-prescale down counter with load, a sticky
zero flag and a borrow pulse on wrap.

Counting: while en_i is high at rising clock edges, count_o
decrements by one once every prescale_i+1 enabled cycles. With
prescale_i equal to 0 the count decrements on every enabled cycle;
with prescale_i equal to 2 it decrements on every third enabled
cycle. The first decrement after reset release, after a load, or
after the previous decrement needs the full prescale_i+1 enabled
cycles. While en_i is low, count_o holds and the prescale phase is
preserved, so counting resumes where it left off when en_i goes
high again.

Load: when load_i is high at a rising edge, count_o takes
load_data_i at that edge, regardless of en_i, and the prescale
phase restarts. Load works while en_i is low. A load does not by
itself set or clear zero_flag_o, even when the loaded value is 0,
except that zero_clear_i high in the same cycle as the load clears
zero_flag_o. A load never pulses borrow_o.

Zero and borrow: zero_o is high exactly while count_o equals 0,
independent of en_i and prescale_i. When a decrement event moves
count_o from 1 to 0, zero_flag_o is set and stays high across
disabled cycles, loads and later decrements until zero_clear_i is
sampled high at a rising edge; a clear in the same cycle as a
decrement landing on 0 wins, leaving zero_flag_o low. Sitting at 0
with a nonzero prescale does not wrap or pulse borrow_o until the
next decrement event. That event wraps count_o to 255 and pulses
borrow_o high for exactly one cycle; borrow_o is low at all other
times, including while count_o sits at 0.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately forces count_o to 0, zero_flag_o and borrow_o to
0, without waiting for a clock edge, and restarts the prescale
phase.
