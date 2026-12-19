---
schema_version: 1
spec_id: pwm_capture_v1
module: pwm_capture
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: pwm_i, dir: in, width: 1}
  - {name: reg_valid_i, dir: in, width: 1}
  - {name: reg_ready_o, dir: out, width: 1}
  - {name: reg_write_i, dir: in, width: 1}
  - {name: reg_addr_i, dir: in, width: 3}
  - {name: reg_wdata_i, dir: in, width: 16}
  - {name: reg_rdata_o, dir: out, width: 16}
  - {name: irq_o, dir: out, width: 1}
parameters: {COUNT_WIDTH: 16}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low reg_ready_o and irq_o are 0, capture is disabled, the done and overflow flags are 0, period and high-width results are 0, and the limit register holds 0xFFFF
  latency: pwm_i is sampled on each rising edge of clk; a measurement completes at the rising edge where a new rising edge of pwm_i is sampled, and the period/high results and done flag update as a result of that same edge; register writes take effect as a result of the rising edge that accepts them, and register read data is presented combinationally during the read cycle
  handshake: reg_ready_o is high whenever rst_n is high, so a register transaction with reg_valid_i high is accepted at the next rising edge; reg_write_i high means write, low means read; pwm_i is a level input with no handshake and is assumed synchronous to clk
  overflow: if a measurement in progress reaches the limit register value in elapsed cycles without a new rising edge of pwm_i being sampled, the sticky overflow flag sets at that edge, the measurement is abandoned (capturing clears) and the period/high results keep their previous values; a rising edge sampled exactly when the elapsed count equals the limit completes the measurement normally instead of overflowing
  undefined_inputs: unknown (X/Z) input values are not specified; changing the limit register in the middle of a measurement is not specified, so it is held stable while capturing; reg_wdata_i is only sampled on an accepted write
behavior: |
  A PWM capture unit that measures the period and high-pulse width of
  pwm_i in clock cycles, configured and read through a simple register
  interface. pwm_i is sampled at each rising edge of clk; a rising
  edge of pwm_i means pwm_i is sampled high at an edge after being
  sampled low at the previous edge.

  Registers (reg_addr_i): 0 = CTRL (read/write): bit 0 enable,
  bit 1 irq enable, bit 2 clear-flags (write 1 to clear the done and
  overflow flags; always reads as 0); other bits read as 0 and are
  ignored on write. 1 = STATUS (read-only): bit 0 done, bit 1
  overflow, bit 2 capturing. 2 = PERIOD (read-only): last measured
  period in clock cycles. 3 = HIGH (read-only): last measured
  high-pulse width in clock cycles. 4 = LIMIT (read/write): maximum
  measurable period in clock cycles, reset value 0xFFFF; values 0 and
  1 behave as 2. Addresses 5 to 7 read as 0 and ignore writes. Writes
  to read-only registers are ignored. Read data for the addressed
  register is presented on reg_rdata_o during any cycle with
  reg_valid_i high and reg_write_i low.

  Measurement: while CTRL.enable is 1, the first sampled rising edge
  of pwm_i starts a measurement (STATUS.capturing becomes 1) and the
  next sampled rising edge completes it: PERIOD becomes the number of
  clock cycles between the two rising-edge samples, HIGH becomes the
  number of those cycles in which pwm_i was sampled high, STATUS.done
  sets, and a new measurement starts immediately from that same rising
  edge, so consecutive periods are measured back to back. For example
  a waveform sampled high for 4 cycles then low for 6 cycles repeats
  with PERIOD 10 and HIGH 4. done is sticky: it stays set across
  later measurements until cleared. If pwm_i never falls, no rising
  edge occurs and no measurement completes.

  Enable behaviour: while CTRL.enable is 0 no measurement starts or
  completes, STATUS.capturing is 0, and PERIOD, HIGH and the flags
  keep their values. Writing enable to 0 abandons any measurement in
  progress, with capturing clearing by the following rising edge.
  Enabling while pwm_i is already high does not start a measurement;
  pwm_i must be sampled low and then high again. A register write
  takes effect after the edge that accepts it, so a measurement event
  at that same edge is governed by the previous enable value.

  Overflow: if the elapsed cycles of a measurement in progress reach
  LIMIT without a new rising edge being sampled, STATUS.overflow sets
  (sticky), capturing clears, the measurement is abandoned, and
  PERIOD and HIGH keep their previous values. A rising edge sampled
  exactly at the limit completes normally with PERIOD equal to LIMIT.
  After an overflow, the next sampled rising edge starts a fresh
  measurement if still enabled. Overflow does not by itself set or
  clear done.

  Flags and interrupt: writing CTRL with bit 2 set clears done and
  overflow as a result of the accepting edge; if a measurement
  completes or overflows at that same edge, the clear wins and the
  flag stays 0, although PERIOD and HIGH still update on a completion.
  irq_o is high exactly while CTRL.irq-enable is 1 and at least one of
  done or overflow is set.

  Reset: rst_n is asynchronous and active low. Asserting it at any
  time immediately disables capture, clears done, overflow, PERIOD and
  HIGH, restores LIMIT to 0xFFFF and drives reg_ready_o and irq_o low,
  without waiting for a clock edge.
---
# pwm_capture_v1

A PWM capture unit that measures the period and high-pulse width of
pwm_i in clock cycles, configured and read through a simple register
interface. pwm_i is sampled at each rising edge of clk; a rising
edge of pwm_i means pwm_i is sampled high at an edge after being
sampled low at the previous edge.

Registers (reg_addr_i): 0 = CTRL (read/write): bit 0 enable,
bit 1 irq enable, bit 2 clear-flags (write 1 to clear the done and
overflow flags; always reads as 0); other bits read as 0 and are
ignored on write. 1 = STATUS (read-only): bit 0 done, bit 1
overflow, bit 2 capturing. 2 = PERIOD (read-only): last measured
period in clock cycles. 3 = HIGH (read-only): last measured
high-pulse width in clock cycles. 4 = LIMIT (read/write): maximum
measurable period in clock cycles, reset value 0xFFFF; values 0 and
1 behave as 2. Addresses 5 to 7 read as 0 and ignore writes. Writes
to read-only registers are ignored. Read data for the addressed
register is presented on reg_rdata_o during any cycle with
reg_valid_i high and reg_write_i low.

Measurement: while CTRL.enable is 1, the first sampled rising edge
of pwm_i starts a measurement (STATUS.capturing becomes 1) and the
next sampled rising edge completes it: PERIOD becomes the number of
clock cycles between the two rising-edge samples, HIGH becomes the
number of those cycles in which pwm_i was sampled high, STATUS.done
sets, and a new measurement starts immediately from that same rising
edge, so consecutive periods are measured back to back. For example
a waveform sampled high for 4 cycles then low for 6 cycles repeats
with PERIOD 10 and HIGH 4. done is sticky: it stays set across
later measurements until cleared. If pwm_i never falls, no rising
edge occurs and no measurement completes.

Enable behaviour: while CTRL.enable is 0 no measurement starts or
completes, STATUS.capturing is 0, and PERIOD, HIGH and the flags
keep their values. Writing enable to 0 abandons any measurement in
progress, with capturing clearing by the following rising edge.
Enabling while pwm_i is already high does not start a measurement;
pwm_i must be sampled low and then high again. A register write
takes effect after the edge that accepts it, so a measurement event
at that same edge is governed by the previous enable value.

Overflow: if the elapsed cycles of a measurement in progress reach
LIMIT without a new rising edge being sampled, STATUS.overflow sets
(sticky), capturing clears, the measurement is abandoned, and
PERIOD and HIGH keep their previous values. A rising edge sampled
exactly at the limit completes normally with PERIOD equal to LIMIT.
After an overflow, the next sampled rising edge starts a fresh
measurement if still enabled. Overflow does not by itself set or
clear done.

Flags and interrupt: writing CTRL with bit 2 set clears done and
overflow as a result of the accepting edge; if a measurement
completes or overflows at that same edge, the clear wins and the
flag stays 0, although PERIOD and HIGH still update on a completion.
irq_o is high exactly while CTRL.irq-enable is 1 and at least one of
done or overflow is set.

Reset: rst_n is asynchronous and active low. Asserting it at any
time immediately disables capture, clears done, overflow, PERIOD and
HIGH, restores LIMIT to 0xFFFF and drives reg_ready_o and irq_o low,
without waiting for a clock edge.
