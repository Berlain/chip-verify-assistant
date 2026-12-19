---
schema_version: 1
spec_id: counter_v1
module: counter
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: en_i, dir: in, width: 1}
  - {name: count_o, dir: out, width: 8}
  - {name: overflow_o, dir: out, width: 1}
parameters: {WIDTH: 8}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: count_o clears to zero while rst_n is low
  latency: count_o updates on the rising edge after en_i is sampled
  handshake: none; en_i is a level enable sampled each rising edge
  overflow: overflow_o asserts when en_i and count_o is all ones; count wraps
  undefined_inputs: en_i unknown is treated as disabled by the verdict TB
behavior: |
  An 8-bit up counter. While en_i is high at a rising clock edge the
  count increments by one; while en_i is low the count holds.
---
# counter_v1

Example spec for the B1 pipeline skeleton (self-written, public).
