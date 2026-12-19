---
schema_version: 1
spec_id: i2c_target_v1
module: i2c_target
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: scl_i, dir: in, width: 1}
  - {name: sda_i, dir: in, width: 1}
  - {name: sda_o, dir: out, width: 1}
  - {name: sda_oe, dir: out, width: 1}
parameters: {SLAVE_ADDR: 66, REG_COUNT: 4}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
  - open_drain_sda
semantics:
  reset: asynchronous active-low; while rst_n is low sda_oe is 0 so the target releases SDA, all four registers read as 0, the register pointer is 0, and any transaction in progress is abandoned; after release the target waits for a START condition
  latency: scl_i and sda_i are asynchronous to clk and are synchronised internally, so clk must run much faster than SCL; bus-visible timing follows the I2C rules, the target changes its SDA drive only while SCL is low, presents ACK by pulling SDA low before the ninth SCL rising edge and releases it after the ninth SCL falling edge, and presents each read data bit before the SCL rising edge that clocks it
  handshake: START is SDA falling while SCL is high, STOP is SDA rising while SCL is high, and a repeated START is recognised in place of STOP; after START the target receives a 7-bit address and a read/write bit, most significant bit first, and ACKs only if the address equals 0x42, otherwise it stays silent, releasing SDA, until the next START or STOP
  overflow: the register pointer is two bits and wraps modulo 4, so writing or ACKed reading past register 3 continues at register 0; there is no other overflow or error response, an unmatched address is answered with silence (NACK) rather than an error code
  undefined_inputs: unknown (X/Z) input values are not specified; this is a subset, clock stretching, general call, 10-bit addressing, multi-master arbitration and high-speed mode are not supported and their behaviour is not specified; SCL and SDA glitches shorter than a few clk cycles are not specified
behavior: |
  An I2C target (slave) subset with a 4-byte register file at
  7-bit address 0x42. The open-drain SDA line is modelled with
  separate ports: sda_i is the resolved bus level, sda_o is
  always 0, and sda_oe high means the target pulls SDA low while
  sda_oe low means it releases the line. The target never drives
  SDA high and never stretches SCL; scl_i is an input only. clk
  must run much faster than SCL so the asynchronous bus inputs
  can be synchronised.

  Addressing: a START condition (SDA falling while SCL is high)
  begins a transaction and a STOP condition (SDA rising while SCL
  is high) ends it; a repeated START is accepted wherever STOP
  would be. After START the master sends the 7-bit address and
  the read/write bit, most significant bit first, one bit per
  SCL cycle with SDA stable while SCL is high. On the ninth SCL
  cycle the target ACKs by pulling SDA low if the address is
  0x42. If the address is anything else the target does not ACK,
  keeps SDA released, ignores the rest of the transaction, and
  waits for the next START or STOP; no register and not the
  pointer changes.

  Writing: after an address match with the write bit, the first
  data byte is a register pointer; its low two bits select one
  of the four registers and its upper bits are ignored. Each
  following data byte is stored into the pointed-to register,
  after which the pointer increments modulo 4, so a multi-byte
  write fills consecutive registers and wraps from register 3
  to register 0. Every received byte, including the pointer
  byte, is ACKed on its ninth SCL cycle. A write transaction
  containing only the pointer byte changes no register. The
  pointer keeps its value across STOP and repeated START.

  Reading: after an address match with the read bit, the target
  transmits the pointed-to register, most significant bit first,
  changing SDA only while SCL is low. On the ninth SCL cycle
  the master ACKs or NACKs. If the master ACKs, the pointer
  increments modulo 4 and the target transmits the next
  register. If the master NACKs, the pointer does not change,
  the target releases SDA and ignores further SCL cycles until
  the next START or STOP.

  Reset: rst_n is asynchronous and active low. Asserting it at
  any time immediately releases SDA (sda_oe low), clears all
  four registers to 0, sets the pointer to 0 and abandons any
  transaction in progress, without waiting for a clk edge or a
  bus condition. After release the target waits for START.

  Subset boundary: only the behaviour above is specified. Clock
  stretching, general call, 10-bit addressing, multi-master
  arbitration and high-speed mode are not supported.
---
# i2c_target_v1

An I2C target (slave) subset with a 4-byte register file at
7-bit address 0x42. The open-drain SDA line is modelled with
separate ports: sda_i is the resolved bus level, sda_o is
always 0, and sda_oe high means the target pulls SDA low while
sda_oe low means it releases the line. The target never drives
SDA high and never stretches SCL; scl_i is an input only. clk
must run much faster than SCL so the asynchronous bus inputs
can be synchronised.

Addressing: a START condition (SDA falling while SCL is high)
begins a transaction and a STOP condition (SDA rising while SCL
is high) ends it; a repeated START is accepted wherever STOP
would be. After START the master sends the 7-bit address and
the read/write bit, most significant bit first, one bit per
SCL cycle with SDA stable while SCL is high. On the ninth SCL
cycle the target ACKs by pulling SDA low if the address is
0x42. If the address is anything else the target does not ACK,
keeps SDA released, ignores the rest of the transaction, and
waits for the next START or STOP; no register and not the
pointer changes.

Writing: after an address match with the write bit, the first
data byte is a register pointer; its low two bits select one
of the four registers and its upper bits are ignored. Each
following data byte is stored into the pointed-to register,
after which the pointer increments modulo 4, so a multi-byte
write fills consecutive registers and wraps from register 3
to register 0. Every received byte, including the pointer
byte, is ACKed on its ninth SCL cycle. A write transaction
containing only the pointer byte changes no register. The
pointer keeps its value across STOP and repeated START.

Reading: after an address match with the read bit, the target
transmits the pointed-to register, most significant bit first,
changing SDA only while SCL is low. On the ninth SCL cycle
the master ACKs or NACKs. If the master ACKs, the pointer
increments modulo 4 and the target transmits the next
register. If the master NACKs, the pointer does not change,
the target releases SDA and ignores further SCL cycles until
the next START or STOP.

Reset: rst_n is asynchronous and active low. Asserting it at
any time immediately releases SDA (sda_oe low), clears all
four registers to 0, sets the pointer to 0 and abandons any
transaction in progress, without waiting for a clk edge or a
bus condition. After release the target waits for START.

Subset boundary: only the behaviour above is specified. Clock
stretching, general call, 10-bit addressing, multi-master
arbitration and high-speed mode are not supported.
