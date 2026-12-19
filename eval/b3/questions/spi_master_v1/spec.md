---
schema_version: 1
spec_id: spi_master_v1
module: spi_master
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: start_i, dir: in, width: 1}
  - {name: tx_data_i, dir: in, width: 8}
  - {name: div_i, dir: in, width: 4}
  - {name: miso_i, dir: in, width: 1}
  - {name: busy_o, dir: out, width: 1}
  - {name: done_o, dir: out, width: 1}
  - {name: rx_data_o, dir: out, width: 8}
  - {name: sck_o, dir: out, width: 1}
  - {name: mosi_o, dir: out, width: 1}
  - {name: cs_n_o, dir: out, width: 1}
parameters: {DATA_WIDTH: 8, DIV_WIDTH: 4}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low busy_o and done_o are 0, cs_n_o is 1, sck_o is 0, mosi_o is 0 and rx_data_o is 0, and asserting rst_n in the middle of a transfer aborts that transfer immediately with no done_o pulse
  latency: a transfer is accepted at a rising clk edge where start_i is high and busy_o is low; at that edge busy_o rises, cs_n_o falls and mosi_o takes the most significant transmit bit; the first sck_o rising edge follows div_i+1 clk cycles later, every sck_o high phase and low phase lasts div_i+1 clk cycles, and done_o pulses for exactly one clk cycle beginning 17*(div_i+1) clk cycles after the accept edge, at which point busy_o falls, cs_n_o rises and rx_data_o holds the received byte
  handshake: start_i is a level input sampled at rising clk edges; a start_i sampled while busy_o is high is ignored and not queued; tx_data_i and div_i are sampled only at the accept edge, so changing them during a transfer has no effect on that transfer; a new transfer may be accepted at the first rising edge after the done_o cycle
  overflow: not applicable to data, but the divider range is fully defined, div_i from 0 to 15 gives sck_o half-periods of 1 to 16 clk cycles with no other scaling, and back-to-back transfers do not accumulate timing error
  undefined_inputs: unknown (X/Z) input values are not specified; miso_i is only sampled at the clk edges that raise sck_o and is otherwise ignored; start_i held high across the end of a transfer starts a new transfer at the first edge where busy_o is low
behavior: |
  An SPI master, mode 0 (CPOL=0, CPHA=0), transferring one 8-bit
  byte per request, most significant bit first, with a programmable
  clock divider.

  Idle and accept: while idle cs_n_o is high, sck_o is low and
  busy_o is low. When start_i is high at a rising clk edge while
  busy_o is low, the transfer is accepted at that edge: busy_o
  rises, cs_n_o falls, mosi_o presents bit 7 of tx_data_i, and
  tx_data_i and div_i are captured for this transfer. A start_i
  sampled while busy_o is high is ignored and not queued, and
  changing tx_data_i or div_i during a transfer does not affect it.

  Clocking: sck_o idles low. The first sck_o rising edge occurs
  div_i+1 clk cycles after the accept edge. Each sck_o high phase
  and each sck_o low phase lasts exactly div_i+1 clk cycles, so
  with div_i equal to 0 sck_o toggles every clk cycle and with
  div_i equal to 2 each phase lasts three clk cycles. There are
  exactly eight sck_o rising edges and eight sck_o falling edges
  per transfer. After the eighth falling edge sck_o stays low for
  a further div_i+1 clk cycles, and then the transfer ends.

  Data: mosi_o presents the transmit byte most significant bit
  first, bit 7 from the accept edge, and changes to the next bit
  at each of the first seven sck_o falling edges, so the bit
  sampled by a mode-0 slave at each sck_o rising edge is stable
  throughout the preceding low phase. miso_i is sampled at the
  clk edge that raises sck_o; the value sampled at the first
  rising edge becomes bit 7 of the received byte and the value at
  the eighth rising edge becomes bit 0. After the transfer mosi_o
  holds the last transmitted bit until the next accept or reset.

  Completion: done_o pulses high for exactly one clk cycle,
  beginning 17*(div_i+1) clk cycles after the accept edge. In the
  done_o cycle busy_o is low, cs_n_o is high, sck_o is low and
  rx_data_o holds the received byte. rx_data_o then holds that
  byte until the next transfer completes or reset is asserted. A
  new transfer may be accepted at the first rising edge after the
  done_o cycle, so transfers can run back to back with one idle
  cycle between the done_o cycle and the next accept edge at the
  earliest.

  Reset: rst_n is asynchronous and active low. Asserting it at
  any time immediately forces busy_o and done_o low, cs_n_o high,
  sck_o low, mosi_o low and rx_data_o to 0, without waiting for a
  clk edge. A transfer interrupted by reset produces no done_o
  pulse, and after reset is released the master is idle and ready
  to accept a new transfer.
---
# spi_master_v1

An SPI master, mode 0 (CPOL=0, CPHA=0), transferring one 8-bit
byte per request, most significant bit first, with a programmable
clock divider.

Idle and accept: while idle cs_n_o is high, sck_o is low and
busy_o is low. When start_i is high at a rising clk edge while
busy_o is low, the transfer is accepted at that edge: busy_o
rises, cs_n_o falls, mosi_o presents bit 7 of tx_data_i, and
tx_data_i and div_i are captured for this transfer. A start_i
sampled while busy_o is high is ignored and not queued, and
changing tx_data_i or div_i during a transfer does not affect it.

Clocking: sck_o idles low. The first sck_o rising edge occurs
div_i+1 clk cycles after the accept edge. Each sck_o high phase
and each sck_o low phase lasts exactly div_i+1 clk cycles, so
with div_i equal to 0 sck_o toggles every clk cycle and with
div_i equal to 2 each phase lasts three clk cycles. There are
exactly eight sck_o rising edges and eight sck_o falling edges
per transfer. After the eighth falling edge sck_o stays low for
a further div_i+1 clk cycles, and then the transfer ends.

Data: mosi_o presents the transmit byte most significant bit
first, bit 7 from the accept edge, and changes to the next bit
at each of the first seven sck_o falling edges, so the bit
sampled by a mode-0 slave at each sck_o rising edge is stable
throughout the preceding low phase. miso_i is sampled at the
clk edge that raises sck_o; the value sampled at the first
rising edge becomes bit 7 of the received byte and the value at
the eighth rising edge becomes bit 0. After the transfer mosi_o
holds the last transmitted bit until the next accept or reset.

Completion: done_o pulses high for exactly one clk cycle,
beginning 17*(div_i+1) clk cycles after the accept edge. In the
done_o cycle busy_o is low, cs_n_o is high, sck_o is low and
rx_data_o holds the received byte. rx_data_o then holds that
byte until the next transfer completes or reset is asserted. A
new transfer may be accepted at the first rising edge after the
done_o cycle, so transfers can run back to back with one idle
cycle between the done_o cycle and the next accept edge at the
earliest.

Reset: rst_n is asynchronous and active low. Asserting it at
any time immediately forces busy_o and done_o low, cs_n_o high,
sck_o low, mosi_o low and rx_data_o to 0, without waiting for a
clk edge. A transfer interrupted by reset produces no done_o
pulse, and after reset is released the master is idle and ready
to accept a new transfer.
