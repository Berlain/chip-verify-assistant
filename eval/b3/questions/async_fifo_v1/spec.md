---
schema_version: 1
spec_id: async_fifo_v1
module: async_fifo
interface:
  - {name: wr_clk, dir: in, width: 1, clock_domain: wr}
  - {name: wr_rst_n, dir: in, width: 1, clock_domain: wr}
  - {name: wr_en_i, dir: in, width: 1, clock_domain: wr}
  - {name: wr_data_i, dir: in, width: 8, clock_domain: wr}
  - {name: wr_full_o, dir: out, width: 1, clock_domain: wr}
  - {name: rd_clk, dir: in, width: 1, clock_domain: rd}
  - {name: rd_rst_n, dir: in, width: 1, clock_domain: rd}
  - {name: rd_en_i, dir: in, width: 1, clock_domain: rd}
  - {name: rd_data_o, dir: out, width: 8, clock_domain: rd}
  - {name: rd_empty_o, dir: out, width: 1, clock_domain: rd}
parameters: {DATA_WIDTH: 8, DEPTH: 8}
clocking: {clk: dual_wr_rd_rising, reset: async_active_low_per_domain}
constraints:
  - no_latches
  - dual_clock_no_phase_relation
  - gray_code_pointers_with_two_flop_synchronizers
  - depth_is_power_of_two
semantics:
  reset: wr_rst_n and rd_rst_n are asynchronous active-low resets for their own clock domains and are asserted together; while both are low wr_full_o is 0 and rd_empty_o is 1 and all stored data is discarded; resetting only one domain is not specified
  latency: a write is accepted at a rising edge of wr_clk and a read is accepted at a rising edge of rd_clk; wr_full_o asserts as a result of the wr_clk edge that accepts the write filling the FIFO and rd_empty_o asserts as a result of the rd_clk edge that accepts the read draining it; flag deassertion may lag activity in the other domain, with rd_empty_o deasserting within 3 rd_clk rising edges after a write is accepted into an empty FIFO and wr_full_o deasserting within 3 wr_clk rising edges after a read is accepted from a full FIFO
  handshake: a write is accepted exactly when wr_en_i is high and wr_full_o is low at a wr_clk rising edge, and a read is accepted exactly when rd_en_i is high and rd_empty_o is low at a rd_clk rising edge; the output is first-word fall-through, so while rd_empty_o is low rd_data_o presents the oldest stored byte and an accepted read consumes it
  overflow: the FIFO holds DEPTH (8) bytes; a write attempted while wr_full_o is high is not accepted and does not overwrite or disturb stored data, and a read attempted while rd_empty_o is high is not accepted and does not disturb later data; the flags are conservative, so wr_full_o may stay asserted briefly after space has freed and rd_empty_o may stay asserted briefly after data has arrived, but wr_full_o is never low when no space is actually available for an accepted write and rd_empty_o is never low when no data is actually available for an accepted read
  undefined_inputs: unknown (X/Z) input values are not specified; wr_data_i is only sampled on an accepted write; rd_data_o is not specified while rd_empty_o is high; the two clocks have no assumed frequency or phase relation
behavior: |
  A dual-clock FIFO of depth 8 carrying bytes from the wr_clk domain
  to the rd_clk domain. The specification is split into a constraint
  zone, which declares required structure, and a behavior zone, which
  states only externally observable behaviour.

  Constraint zone (declared structure, not to be reinvented): the two
  clocks wr_clk and rd_clk are asynchronous with no phase or frequency
  relation. Pointer state crosses each clock-domain boundary only in
  Gray-code form through a two-flip-flop synchronizer in the receiving
  domain: the write pointer is synchronized into the rd_clk domain and
  the read pointer is synchronized into the wr_clk domain. No other
  control state crosses between the domains. DEPTH is a power of two.
  Each domain has its own asynchronous active-low reset, and the two
  resets are asserted together.

  Behavior zone (observable behaviour): bytes accepted in the wr_clk
  domain are read out in the rd_clk domain in the exact order they
  were accepted, with no byte lost, duplicated or reordered, across
  any number of pointer wrap-arounds and under arbitrary relative
  clock rates, including sustained concurrent writing and reading.

  A write is accepted at a wr_clk rising edge exactly when wr_en_i is
  high and wr_full_o is low at that edge. A read is accepted at a
  rd_clk rising edge exactly when rd_en_i is high and rd_empty_o is
  low at that edge; while rd_empty_o is low, rd_data_o presents the
  oldest stored byte, and an accepted read consumes that byte so the
  next byte is presented afterwards.

  The flags are conservative. wr_full_o is high after the write that
  fills the FIFO to 8 bytes, and while it is high further write
  attempts are rejected without disturbing stored data. rd_empty_o is
  high after reset and after the read that drains the last byte, and
  while it is high further read attempts are rejected without
  disturbing later data. Because each flag is computed from
  synchronized state, a flag may lag the other domain's activity:
  rd_empty_o may remain high for up to 3 rd_clk rising edges after a
  write into an empty FIFO before deasserting, and wr_full_o may
  remain high for up to 3 wr_clk rising edges after a read from a
  full FIFO before deasserting. The lag is only ever in the safe
  direction: rd_empty_o is never low unless a byte is actually
  available to read, and wr_full_o is never low unless space is
  actually available for a write, so following the flags can never
  cause a false-empty read or a false-full write that loses data. No
  exact flag timing beyond these bounds is specified.

  Reset: asserting both resets discards all stored data; while both
  are low wr_full_o is 0 and rd_empty_o is 1, and after both are
  released the FIFO is empty and usable for new writes and reads.
---
# async_fifo_v1

A dual-clock FIFO of depth 8 carrying bytes from the wr_clk domain
to the rd_clk domain. The specification is split into a constraint
zone, which declares required structure, and a behavior zone, which
states only externally observable behaviour.

Constraint zone (declared structure, not to be reinvented): the two
clocks wr_clk and rd_clk are asynchronous with no phase or frequency
relation. Pointer state crosses each clock-domain boundary only in
Gray-code form through a two-flip-flop synchronizer in the receiving
domain: the write pointer is synchronized into the rd_clk domain and
the read pointer is synchronized into the wr_clk domain. No other
control state crosses between the domains. DEPTH is a power of two.
Each domain has its own asynchronous active-low reset, and the two
resets are asserted together.

Behavior zone (observable behaviour): bytes accepted in the wr_clk
domain are read out in the rd_clk domain in the exact order they
were accepted, with no byte lost, duplicated or reordered, across
any number of pointer wrap-arounds and under arbitrary relative
clock rates, including sustained concurrent writing and reading.

A write is accepted at a wr_clk rising edge exactly when wr_en_i is
high and wr_full_o is low at that edge. A read is accepted at a
rd_clk rising edge exactly when rd_en_i is high and rd_empty_o is
low at that edge; while rd_empty_o is low, rd_data_o presents the
oldest stored byte, and an accepted read consumes that byte so the
next byte is presented afterwards.

The flags are conservative. wr_full_o is high after the write that
fills the FIFO to 8 bytes, and while it is high further write
attempts are rejected without disturbing stored data. rd_empty_o is
high after reset and after the read that drains the last byte, and
while it is high further read attempts are rejected without
disturbing later data. Because each flag is computed from
synchronized state, a flag may lag the other domain's activity:
rd_empty_o may remain high for up to 3 rd_clk rising edges after a
write into an empty FIFO before deasserting, and wr_full_o may
remain high for up to 3 wr_clk rising edges after a read from a
full FIFO before deasserting. The lag is only ever in the safe
direction: rd_empty_o is never low unless a byte is actually
available to read, and wr_full_o is never low unless space is
actually available for a write, so following the flags can never
cause a false-empty read or a false-full write that loses data. No
exact flag timing beyond these bounds is specified.

Reset: asserting both resets discards all stored data; while both
are low wr_full_o is 0 and rd_empty_o is 1, and after both are
released the FIFO is empty and usable for new writes and reads.
