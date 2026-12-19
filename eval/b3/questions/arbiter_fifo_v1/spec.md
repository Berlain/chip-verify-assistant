---
schema_version: 1
spec_id: arbiter_fifo_v1
module: arbiter_fifo
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: req_i, dir: in, width: 2}
  - {name: data0_i, dir: in, width: 8}
  - {name: data1_i, dir: in, width: 8}
  - {name: grant_o, dir: out, width: 2}
  - {name: out_valid_o, dir: out, width: 1}
  - {name: out_ready_i, dir: in, width: 1}
  - {name: out_data_o, dir: out, width: 8}
  - {name: out_src_o, dir: out, width: 1}
  - {name: full_o, dir: out, width: 1}
  - {name: empty_o, dir: out, width: 1}
  - {name: count_o, dir: out, width: 4}
parameters: {DEPTH: 8, DATA_WIDTH: 8}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low grant_o is 0, count_o is 0, empty_o is 1, full_o and out_valid_o are 0, out_src_o is 0, stored entries are discarded, and requester 0 has priority for the first grant after release
  latency: grant_o is combinational within a cycle; a grant shown in a cycle means that requester's data is accepted into the FIFO at the rising edge ending that cycle, and the accepted entry can appear at the output from the following cycle at the earliest
  handshake: a requester holds req_i and its data stable until a cycle in which its grant_o bit is high; grant_o is one-hot or zero, a grant bit is high only for a requesting requester, and at most one entry is accepted per cycle; the output is first-word fall-through, out_valid_o is high exactly while the FIFO is non-empty, out_data_o and out_src_o present the oldest entry, and a rising edge with out_valid_o and out_ready_i both high consumes that entry
  overflow: the FIFO holds DEPTH (8) entries; while full_o is high and no output entry is consumed in the same cycle, grant_o is 0 and arbitration pauses with requests held, not dropped or reordered; if an entry is consumed in the same cycle while full, one grant may be issued in that cycle and the count stays at DEPTH; consuming while empty has no effect
  undefined_inputs: unknown (X/Z) input values are not specified; a requester's data is only sampled in a cycle where its grant bit is high, so data may change freely while its request is low; out_data_o is not specified while empty_o is high
behavior: |
  A two-requester round-robin arbiter feeding an 8-entry output FIFO.
  Each FIFO entry carries the accepted data byte plus the identity of
  the requester it came from.

  Arbitration: in any cycle where at least one requester is requesting
  and the FIFO can accept an entry (it is not full, or it is full but
  an output entry is being consumed in the same cycle), exactly one
  grant bit is high. When both requesters request, the grant goes to
  the requester that was not granted most recently, so under continuous
  dual requests grants strictly alternate between requester 0 and
  requester 1. After reset, requester 0 wins the first dual request.
  When only one requester requests it is granted in that same cycle
  (the arbiter is work-conserving), including repeatedly on consecutive
  cycles. A grant means the granted requester's data byte is stored
  into the FIFO at the rising edge ending that cycle; the requester
  may then drop its request or present a new request with new data.

  Full behaviour: full_o is high exactly while the FIFO holds 8
  entries and empty_o is high exactly while it holds 0; count_o is the
  number of stored entries. While the FIFO is full and no entry is
  consumed in that cycle, grant_o is 0: arbitration pauses, no entry
  is overwritten or dropped, and held requests keep their relative
  priority, so the requester that would have been granted next is
  granted first once space frees. If out_ready_i consumes an entry in
  a cycle while the FIFO is full, a grant is issued in that same cycle
  and count_o stays at 8.

  Output: entries leave in the exact order they were accepted.
  out_valid_o is high exactly while the FIFO is non-empty, out_data_o
  is the oldest stored byte and out_src_o is 0 if that entry came from
  requester 0 and 1 if it came from requester 1 (out_src_o is 0 while
  empty). An entry is consumed at a rising edge where out_valid_o and
  out_ready_i are both high; the next entry, if any, is presented in
  the following cycle. Accepting a new entry in the same cycle as a
  consumption keeps count_o unchanged and preserves order, with the
  new entry going to the tail. Asserting out_ready_i while empty
  consumes nothing and does not disturb later entries.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately discards all stored entries, drives count_o to 0,
  empty_o to 1, full_o, out_valid_o and grant_o to 0 and out_src_o to
  0, and restores requester 0 as the priority requester, without
  waiting for a clock edge.
---
# arbiter_fifo_v1

A two-requester round-robin arbiter feeding an 8-entry output FIFO.
Each FIFO entry carries the accepted data byte plus the identity of
the requester it came from.

Arbitration: in any cycle where at least one requester is requesting
and the FIFO can accept an entry (it is not full, or it is full but
an output entry is being consumed in the same cycle), exactly one
grant bit is high. When both requesters request, the grant goes to
the requester that was not granted most recently, so under continuous
dual requests grants strictly alternate between requester 0 and
requester 1. After reset, requester 0 wins the first dual request.
When only one requester requests it is granted in that same cycle
(the arbiter is work-conserving), including repeatedly on consecutive
cycles. A grant means the granted requester's data byte is stored
into the FIFO at the rising edge ending that cycle; the requester
may then drop its request or present a new request with new data.

Full behaviour: full_o is high exactly while the FIFO holds 8
entries and empty_o is high exactly while it holds 0; count_o is the
number of stored entries. While the FIFO is full and no entry is
consumed in that cycle, grant_o is 0: arbitration pauses, no entry
is overwritten or dropped, and held requests keep their relative
priority, so the requester that would have been granted next is
granted first once space frees. If out_ready_i consumes an entry in
a cycle while the FIFO is full, a grant is issued in that same cycle
and count_o stays at 8.

Output: entries leave in the exact order they were accepted.
out_valid_o is high exactly while the FIFO is non-empty, out_data_o
is the oldest stored byte and out_src_o is 0 if that entry came from
requester 0 and 1 if it came from requester 1 (out_src_o is 0 while
empty). An entry is consumed at a rising edge where out_valid_o and
out_ready_i are both high; the next entry, if any, is presented in
the following cycle. Accepting a new entry in the same cycle as a
consumption keeps count_o unchanged and preserves order, with the
new entry going to the tail. Asserting out_ready_i while empty
consumes nothing and does not disturb later entries.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately discards all stored entries, drives count_o to 0,
empty_o to 1, full_o, out_valid_o and grant_o to 0 and out_src_o to
0, and restores requester 0 as the priority requester, without
waiting for a clock edge.
