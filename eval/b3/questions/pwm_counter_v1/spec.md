---
schema_version: 1
spec_id: pwm_counter_v1
module: pwm_counter
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: enable_i, dir: in, width: 1}
  - {name: period_i, dir: in, width: 8}
  - {name: duty_i, dir: in, width: 8}
  - {name: pwm_o, dir: out, width: 1}
  - {name: period_done_o, dir: out, width: 1}
parameters: {WIDTH: 8}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low pwm_o and period_done_o are 0 and no period is in progress, so after release a period starts only when enable_i is sampled high
  latency: all inputs are sampled on the rising edge of clk and pwm_o and period_done_o change only as a result of a rising edge or reset assertion; a period lasts exactly period_i cycles as latched at its start, and period_done_o pulses for one cycle on the edge that completes a period, which is also the first cycle of the next period when enable_i stays high
  handshake: none; enable_i, period_i and duty_i are level inputs sampled each rising edge; period_i and duty_i are latched at the start of each period, so changes during a period take effect from the next period
  overflow: duty_i greater than or equal to period_i gives a continuously high pwm_o while enabled, and duty_i of 0 gives a continuously low pwm_o, with period_done_o still pulsing at each period end; period_i of 0 starts no period, pwm_o stays low and period_done_o never pulses until a nonzero period_i is sampled while enable_i is high
  undefined_inputs: unknown (X/Z) input values are not specified
behavior: |
  A pulse-width modulation generator. A period lasts period_i
  clock cycles, of which the first duty_i cycles drive pwm_o high
  and the remaining cycles drive it low, repeating while enabled.

  Starting and configuration: when enable_i is sampled high at a
  rising edge while no period is in progress, a period starts at
  that edge, latching period_i and duty_i for the whole period,
  and pwm_o goes high at that edge unless duty_i is 0. Changes to
  period_i or duty_i during a period do not affect the period in
  progress; the new values are latched when the next period
  starts. When a period completes and enable_i is still high, the
  next period starts immediately on the completing edge with the
  then-current period_i and duty_i, and period_done_o pulses high
  for exactly that one cycle. If the period_i sampled at a period
  start is 0, no period starts: pwm_o stays low, period_done_o
  does not pulse, and a period starts at the first later edge
  where enable_i is high and period_i is nonzero; if a completing
  period is followed by period_i of 0, period_done_o still pulses
  for the completed period and then the output stays idle as
  above.

  Duty extremes: duty_i of 0 keeps pwm_o low for the whole period
  while period_done_o still pulses at each period end. duty_i
  greater than or equal to period_i keeps pwm_o high for the whole
  period, including across the period boundary, while
  period_done_o still pulses at each period end. A period_i of 1
  completes every cycle, so period_done_o pulses on every cycle
  while enabled and pwm_o follows whether duty_i is nonzero.

  Enable: while enable_i is sampled low, pwm_o is low and no
  period is in progress; sampling enable_i low in the middle of a
  period abandons that period with no period_done_o pulse, and
  the next period starts fresh from its beginning when enable_i
  is sampled high again, latching the then-current period_i and
  duty_i. enable_i low on the edge that would complete a period
  likewise suppresses the period_done_o pulse.

  Reset: rst_n is asynchronous and active low. Asserting it at
  any time immediately forces pwm_o and period_done_o low and
  abandons any period in progress, without waiting for a clock
  edge.
---
# pwm_counter_v1

A pulse-width modulation generator. A period lasts period_i
clock cycles, of which the first duty_i cycles drive pwm_o high
and the remaining cycles drive it low, repeating while enabled.

Starting and configuration: when enable_i is sampled high at a
rising edge while no period is in progress, a period starts at
that edge, latching period_i and duty_i for the whole period,
and pwm_o goes high at that edge unless duty_i is 0. Changes to
period_i or duty_i during a period do not affect the period in
progress; the new values are latched when the next period
starts. When a period completes and enable_i is still high, the
next period starts immediately on the completing edge with the
then-current period_i and duty_i, and period_done_o pulses high
for exactly that one cycle. If the period_i sampled at a period
start is 0, no period starts: pwm_o stays low, period_done_o
does not pulse, and a period starts at the first later edge
where enable_i is high and period_i is nonzero; if a completing
period is followed by period_i of 0, period_done_o still pulses
for the completed period and then the output stays idle as
above.

Duty extremes: duty_i of 0 keeps pwm_o low for the whole period
while period_done_o still pulses at each period end. duty_i
greater than or equal to period_i keeps pwm_o high for the whole
period, including across the period boundary, while
period_done_o still pulses at each period end. A period_i of 1
completes every cycle, so period_done_o pulses on every cycle
while enabled and pwm_o follows whether duty_i is nonzero.

Enable: while enable_i is sampled low, pwm_o is low and no
period is in progress; sampling enable_i low in the middle of a
period abandons that period with no period_done_o pulse, and
the next period starts fresh from its beginning when enable_i
is sampled high again, latching the then-current period_i and
duty_i. enable_i low on the edge that would complete a period
likewise suppresses the period_done_o pulse.

Reset: rst_n is asynchronous and active low. Asserting it at
any time immediately forces pwm_o and period_done_o low and
abandons any period in progress, without waiting for a clock
edge.
