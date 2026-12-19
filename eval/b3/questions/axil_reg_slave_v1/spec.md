---
schema_version: 1
spec_id: axil_reg_slave_v1
module: axil_reg_slave
interface:
  - {name: clk, dir: in, width: 1}
  - {name: rst_n, dir: in, width: 1}
  - {name: awaddr_i, dir: in, width: 8}
  - {name: awvalid_i, dir: in, width: 1}
  - {name: awready_o, dir: out, width: 1}
  - {name: wdata_i, dir: in, width: 32}
  - {name: wstrb_i, dir: in, width: 4}
  - {name: wvalid_i, dir: in, width: 1}
  - {name: wready_o, dir: out, width: 1}
  - {name: bresp_o, dir: out, width: 2}
  - {name: bvalid_o, dir: out, width: 1}
  - {name: bready_i, dir: in, width: 1}
  - {name: araddr_i, dir: in, width: 8}
  - {name: arvalid_i, dir: in, width: 1}
  - {name: arready_o, dir: out, width: 1}
  - {name: rdata_o, dir: out, width: 32}
  - {name: rresp_o, dir: out, width: 2}
  - {name: rvalid_o, dir: out, width: 1}
  - {name: rready_i, dir: in, width: 1}
parameters: {ADDR_WIDTH: 8, DATA_WIDTH: 32, REG_COUNT: 4}
clocking: {clk: rising, reset: async_active_low}
constraints:
  - no_latches
  - single_clock
semantics:
  reset: asynchronous active-low; while rst_n is low awready_o, wready_o, arready_o, bvalid_o and rvalid_o are 0, bresp_o and rresp_o are 0, rdata_o is 0 and all four registers are 0; after release awready_o, wready_o and arready_o are high and any transaction interrupted by reset is abandoned with no response
  latency: a channel transfer happens at a rising clk edge where its valid and ready are both high; bvalid_o rises in the cycle immediately after the edge at which the second of AW and W is accepted, and rvalid_o rises in the cycle immediately after the AR accept edge, with rdata_o and the response valid in that same cycle
  handshake: AW and W are independent and may arrive in either order or the same cycle, the write executes when both have been accepted; awready_o is high exactly while no AW is waiting for its W or for the write response to complete, wready_o likewise for W, and arready_o is high exactly while no read response is outstanding; bvalid_o and bresp_o are held stable until a bready_i handshake and rvalid_o, rdata_o and rresp_o are held stable until an rready_i handshake, however long the master waits
  overflow: there is no overflow, but addresses 0x00, 0x04, 0x08 and 0x0C are the only mapped addresses, any other address including unaligned ones is answered SLVERR (2'b10), an unmapped write changes no register, and an unmapped read returns rdata_o equal to 0
  undefined_inputs: unknown (X/Z) input values are not specified; the master is assumed to hold valid high and its payload stable until the channel handshake, and behaviour is not specified if it does not; payload inputs are only sampled at their channel handshake, and bresp_o, rresp_o and rdata_o are only specified while their valid is high
behavior: |
  An AXI4-Lite register slave with four 32-bit registers at byte
  addresses 0x00, 0x04, 0x08 and 0x0C. Each channel transfer
  happens at a rising clk edge where valid and ready are both
  high. Reads and writes are independent and may be in flight at
  the same time.

  Writing: the AW and W channels are accepted independently, in
  either order or in the same cycle. awready_o is high while no
  accepted AW is still waiting for its W channel or for the
  write response to complete, and drops in the cycle after an AW
  handshake until the response completes; wready_o behaves the
  same way for the W channel. The write executes at the edge
  where the second of AW and W is accepted. wstrb_i selects
  which byte lanes of the register are replaced by wdata_i,
  lane 0 being the least significant byte; lanes with wstrb_i
  low keep their old value, and a write with wstrb_i equal to 0
  changes nothing but still completes normally. In the cycle
  immediately after the write executes, bvalid_o is high with
  bresp_o equal to OKAY (2'b00) for a mapped address. bvalid_o
  and bresp_o are held stable until a cycle where bready_i is
  high at a rising edge; bvalid_o drops in the following cycle
  and awready_o and wready_o are high again from that cycle, so
  the next write can be accepted immediately.

  Reading: arready_o is high while no read response is
  outstanding and drops in the cycle after an AR handshake. In
  the cycle immediately after the AR accept edge, rvalid_o is
  high with rdata_o holding the addressed register and rresp_o
  equal to OKAY (2'b00). rvalid_o, rdata_o and rresp_o are held
  stable until a cycle where rready_i is high at a rising edge;
  rvalid_o drops in the following cycle and arready_o is high
  again from that cycle.

  Errors: any address other than 0x00, 0x04, 0x08 and 0x0C,
  including unaligned addresses such as 0x02, is unmapped. A
  write to an unmapped address changes no register and its
  response is SLVERR (2'b10). A read from an unmapped address
  returns rdata_o equal to 0 with rresp_o equal to SLVERR.
  Error responses obey the same valid and hold timing as OKAY
  responses.

  Concurrency: a read and a write may complete in the same
  cycle. If an AR handshake and the execution of a write to the
  same register happen at the same rising edge, the read returns
  the register value from before that write.

  Reset: rst_n is asynchronous and active low. Asserting it at
  any time immediately drives awready_o, wready_o, arready_o,
  bvalid_o and rvalid_o low, bresp_o and rresp_o to 0 and
  rdata_o to 0, and clears all four registers to 0, without
  waiting for a clk edge. A transaction interrupted by reset
  produces no response. After reset is released the ready
  outputs are high and the slave accepts new transactions.
---
# axil_reg_slave_v1

An AXI4-Lite register slave with four 32-bit registers at byte
addresses 0x00, 0x04, 0x08 and 0x0C. Each channel transfer
happens at a rising clk edge where valid and ready are both
high. Reads and writes are independent and may be in flight at
the same time.

Writing: the AW and W channels are accepted independently, in
either order or in the same cycle. awready_o is high while no
accepted AW is still waiting for its W channel or for the
write response to complete, and drops in the cycle after an AW
handshake until the response completes; wready_o behaves the
same way for the W channel. The write executes at the edge
where the second of AW and W is accepted. wstrb_i selects
which byte lanes of the register are replaced by wdata_i,
lane 0 being the least significant byte; lanes with wstrb_i
low keep their old value, and a write with wstrb_i equal to 0
changes nothing but still completes normally. In the cycle
immediately after the write executes, bvalid_o is high with
bresp_o equal to OKAY (2'b00) for a mapped address. bvalid_o
and bresp_o are held stable until a cycle where bready_i is
high at a rising edge; bvalid_o drops in the following cycle
and awready_o and wready_o are high again from that cycle, so
the next write can be accepted immediately.

Reading: arready_o is high while no read response is
outstanding and drops in the cycle after an AR handshake. In
the cycle immediately after the AR accept edge, rvalid_o is
high with rdata_o holding the addressed register and rresp_o
equal to OKAY (2'b00). rvalid_o, rdata_o and rresp_o are held
stable until a cycle where rready_i is high at a rising edge;
rvalid_o drops in the following cycle and arready_o is high
again from that cycle.

Errors: any address other than 0x00, 0x04, 0x08 and 0x0C,
including unaligned addresses such as 0x02, is unmapped. A
write to an unmapped address changes no register and its
response is SLVERR (2'b10). A read from an unmapped address
returns rdata_o equal to 0 with rresp_o equal to SLVERR.
Error responses obey the same valid and hold timing as OKAY
responses.

Concurrency: a read and a write may complete in the same
cycle. If an AR handshake and the execution of a write to the
same register happen at the same rising edge, the read returns
the register value from before that write.

Reset: rst_n is asynchronous and active low. Asserting it at
any time immediately drives awready_o, wready_o, arready_o,
bvalid_o and rvalid_o low, bresp_o and rresp_o to 0 and
rdata_o to 0, and clears all four registers to 0, without
waiting for a clk edge. A transaction interrupted by reset
produces no response. After reset is released the ready
outputs are high and the slave accepts new transactions.
