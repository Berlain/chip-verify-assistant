
## stretch_09_i2c_target_fsm.txt

  ...
CITE: module i2c_target_fsm (1) (rtl/i2c_target_fsm.sv:8-73)
TYPE: rtl
----------------------------------------------------------------------
module i2c_target_fsm import i2c_pkg::*;
#(
  parameter int unsigned AcqFifoDepth = 64,
  localparam int unsigned AcqFifoDepthWidth = $clog2(AcqFifoDepth+1)
) (
  ...
  input        rst_ni, // active low reset

  input        scl_i,  // serial clock input from i2c bus
  output logic scl_o,  // serial clock output to i2c bus
  input        sda_i,  // serial data input from i2c bus
  output logic sda_o,  // serial data output to i2c bus
  ...
  input        target_enable_i, // enable target functionality

  input                      tx_fifo_rvalid_i, // indicates there is valid data in tx_fifo
  output logic               tx_fifo_rready_o, // pop entry from tx_fifo
  input [TX_FIFO_WIDTH-1:0]  tx_fifo_rdata_i,  // byte in tx_fifo to be sent to host

  output logic                      acq_fifo_wvalid_o, // high if there is valid data in acq_fifo
  output logic [ACQ_FIFO_WIDTH-1:0] acq_fifo_wdata_o,  // data to write to acq_fifo from target
  input [AcqFifoDepthWidth-1:0]     acq_fifo_depth_i,  // fill level of acq_fifo
  output logic                      acq_fifo_full_o,   // local version of "full"
  input [ACQ_FIFO_WIDTH-1:0]        acq_fifo_rdata_i,  // only used for assertion

  output logic       target_idle_o,    // indicates the target is idle

  input [12:0] t_r_i,      // rise time of both SDA and SCL in clock units
  input [12:0] tsu_dat_i,  // data setup time in clock units
  input [12:0] thd_dat_i,  // data hold time in clock units
  input [30:0] nack_timeout_i,     // max time target may stretch until it should NACK
  input        nack_timeout_en_i,  // enable nack timeout
  input        nack_addr_after_timeout_i,
  input        arbitration_lost_i, // Lost arbitration while transmitting
  input        bus_timeout_i,      // The bus timed out, with SCL held low for too long.

  input        unhandled_tx_stretch_event_i, // An unhandled event requests TX stretching

  // ACK Control Mode signals
  ...
  input              auto_ack_load_i,       // SW requests load of the Auto ACK counter
  input        [8:0] auto_ack_load_value_i, // SW's value to load into the Auto ACK counter
  input              sw_nack_i,             // SW pulses high to NACK while stretching in ack_ctrl
  output logic       ack_ctrl_stretching_o, // Stretching due to zero Auto ACK count
  output logic [7:0] acq_fifo_next_data_o,  // SW uses this for deciding whether to NACK data bytes

  input logic [6:0] target_address0_i,
  ...
  output logic event_target_nack_o,         // this target sent a NACK (this is used to keep count)
  output logic event_cmd_complete_o,        // Command is complete
  output logic event_tx_stretch_o,          // tx transaction is being stretched
  output logic event_unexp_stop_o,          // target received an unexpected stop
  output logic event_tx_arbitration_lost_o, // Arbitration was lost during a read transfer

## stretch_10_i2c_target_fsm.txt

  ...
CITE: module i2c_target_fsm (10) (rtl/i2c_target_fsm.sv:738-827)
TYPE: rtl
----------------------------------------------------------------------
// The transaction hasn't already been NACK'd, and there is
              // room in the ACQ FIFO. Proceed.
              state_d = AddrAckSetup;
            end
          end
        end
      end
      // AddrAckSetup: target pulls SDA low while SCL is low
      AddrAckSetup : begin
        if (scl_i) state_d = AddrAckPulse;
      end
      // AddrAckPulse: target pulls SDA low while SCL is released
      AddrAckPulse : begin
        if (!scl_i) begin
          state_d = AddrAckHold;
          load_tcount = 1'b1;
  ...
        end
      end
      // AddrAckHold: target pulls SDA low while SCL is pulled low
      AddrAckHold : begin
        if (tcount_q == 16'd1) begin
          // Stretch when requested by software or when there is insufficient
          // space to hold the start / address format byte.
          // If there is sufficient space, the format byte is written into the acquisition fifo.
          // Don't stretch when we are unconditionally nacking the next byte
          // anyways.
          if (nack_transaction_q) begin
  ...
            // FIFO.
            state_d = WaitForStop;
          end else if (stretch_addr) begin // !nack_transaction_q
            // Stretching because there is insufficient space to hold the
            // start / address format byte.
            // We should only reach here with !nack_addr_after_timeout_i, since
            // we had enough space for nack_addr_after_timeout_i already,
            // before issuing the ACK.
            state_d = StretchAddr;
          end else if (rw_bit_q) begin
            // Not NACKing automatically, not stretching, and it's a read.
            state_d = TransmitWait;
          end else begin
            // Not NACKing automatically, not stretching, and it's a write.
            state_d = AcquireByte;
          end
  ...
      // TransmitWait: Evaluate whether there are entries to send first
      TransmitWait : begin
        if (stretch_tx) begin
          state_d = StretchTx;
        end else begin
          state_d = TransmitSetup;
        end
      end
      // TransmitSetup: target shifts indexed bit onto SDA while SCL is low
      TransmitSetup : begin
        if (scl_i) state_d = TransmitPulse;
      end
      // TransmitPulse: target shifts indexed bit onto SDA while SCL is released
      TransmitPulse : begin
        if (!scl_i) begin
          state_d = TransmitHold;
          load_tcount = 1'b1;
  ...
        end
      end
      // TransmitHold: target shifts indexed bit onto SDA while SCL is pulled low
      TransmitHold : begin
        if (tcount_q == 16'd1) begin
  ...
      // Wait for clock to become positive.
      TransmitAck : begin
        if (scl_i) begin
          state_d = TransmitAckPulse;
        end

## stretch_11_i2c_target_fsm.txt

  ...
CITE: module i2c_target_fsm (4) (rtl/i2c_target_fsm.sv:232-315)
TYPE: rtl
----------------------------------------------------------------------
// Deserializer for a byte read from the bus on the target side
  assign address0_match = ((input_byte[7:1] & target_mask0_i) == target_address0_i) &&
                          (target_mask0_i != '0);
  assign address1_match = ((input_byte[7:1] & target_mask1_i) == target_address1_i) &&
                          (target_mask1_i != '0);
  assign address_match = (address0_match || address1_match);

  // Shift data in on positive SCL edge
  always_ff @ (posedge clk_i or negedge rst_ni) begin : tgt_input_register
    if (!rst_ni) begin
  ...
    end else if (input_byte_clr) begin
      input_byte <= 8'h00;
    end else if (!scl_i_q && scl_i) begin
      if (!bit_ack) input_byte[7:0] <= {input_byte[6:0], sda_i};  // MSB goes in first
    end
  ...
    if (!rst_ni) begin
      host_ack <= 1'b0;
    end else if (!scl_i_q && scl_i) begin
      if (bit_ack) host_ack <= ~sda_i;
    end
  end

  // An artificial acq_fifo_wready is used here to ensure we always have
  // space to absorb a stop / repeat start format byte.  Without guaranteeing
  // space for this entry, the target module would need to stretch the
  // repeat start / stop indication.  If a system does not support stretching,
  // there's no good way for a stop to be NACK'd.
  // Besides the space necessary for the stop format byte, we also need one
  // space to send a NACK. This means that we can notify software that a NACK
  // has happened while still keeping space for a subsequent stop or repeated
  // start.
  logic [AcqFifoDepthWidth-1:0] acq_fifo_remainder;
  assign acq_fifo_remainder = AcqFifoDepthWidth'(AcqFifoDepth) - acq_fifo_depth_i;
  // This is used for acq_fifo_full_o to send the ACQ FIFO full alert to
  // software.
  assign acq_fifo_plenty_space = acq_fifo_remainder > AcqFifoDepthWidth'(2);
  assign acq_fifo_full_or_last_space = acq_fifo_remainder <= AcqFifoDepthWidth'(1);

  // State definitions
  ...
    // Target function sends ack to external host
    AcquireAckWait, AcquireAckSetup, AcquireAckPulse, AcquireAckHold,
    // Target function clock stretch handling.
    StretchAddrAck, StretchAddrAckSetup, StretchAddr,
    StretchTx, StretchTxSetup,
    StretchAcqFull, StretchAcqSetup
  } state_e;


## stretch_12_i2c_target_fsm.txt

  ...
CITE: module i2c_target_fsm (7) (rtl/i2c_target_fsm.sv:488-583)
TYPE: rtl
----------------------------------------------------------------------
// Nothing is recorded for this case.
          nack_transaction_d = 1'b1;
        end
      end
      // AcquireAckSetup: target pulls SDA low while SCL is low
      AcquireAckSetup : begin
        target_idle_o = 1'b0;
  ...
        transmitting_o = 1'b1;
      end
      // AcquireAckPulse: target pulls SDA low while SCL is released
      AcquireAckPulse : begin
        target_idle_o = 1'b0;
  ...
        transmitting_o = 1'b1;
      end
      // AcquireAckHold: target pulls SDA low while SCL is pulled low
      AcquireAckHold : begin
        target_idle_o = 1'b0;
  ...
        if (tcount_q == 16'd1) begin
          auto_ack_cnt_d = auto_ack_cnt_q - 1'b1;
          acq_fifo_wvalid_o = ~stretch_rx;          // assert that acq_fifo has space
          acq_fifo_wdata_o = {AcqData, input_byte}; // transfer data to acq_fifo
        end
      end
      // StretchAddrAck: target stretches the clock if matching address cannot be
      // deposited yet. (During ACK phase)
      StretchAddrAck : begin
        target_idle_o = 1'b0;
        scl_d = 1'b0;
        actively_stretching = stretch_addr;

        if (nack_timeout) begin
  ...
        end
      end
      // StretchAddrAckSetup: target pulls SDA low while pulling SCL low for
      // setup time. This is to prepare the setup time after a stretch.
      StretchAddrAckSetup : begin
        target_idle_o = 1'b0;
        sda_d = 1'b0;
        scl_d = 1'b0;
        transmitting_o = 1'b1;
      end
      // StretchAddr: target stretches the clock if matching address cannot be
      // deposited yet.
      StretchAddr : begin
        target_idle_o = 1'b0;
        scl_d = 1'b0;
        actively_stretching = stretch_addr;

        if (nack_timeout) begin
  ...
          acq_fifo_wvalid_o = !acq_fifo_full_or_last_space;
          acq_fifo_wdata_o = {AcqNackStart, input_byte};
        end else if (!stretch_addr) begin
          acq_fifo_wvalid_o = 1'b1;
          if (restart_det_q) begin
  ...
        end
      end
      // StretchTx: target stretches the clock when tx_fifo is empty
      StretchTx : begin
        target_idle_o = 1'b0;
        scl_d = 1'b0;
        actively_stretching = stretch_tx;

        if (nack_timeout) begin
  ...
        end
      end
      // StretchTxSetup: drive the return data
      StretchTxSetup : begin
        target_idle_o = 1'b0;
        scl_d = 1'b0;
        sda_d = tx_fifo_rdata[3'(bit_idx)];
        transmitting_o = 1'b1;
      end
      // StretchAcqFull: target stretches the clock when acq_fifo is full

## stretch_06_i2c_env_cov.txt

  ...
CITE: file i2c_env_cov (5) (dv/env/i2c_env_cov.sv:274-355)
TYPE: testbench
----------------------------------------------------------------------
//  1 -> NACK
  cp_target_read_ack_nack: coverpoint {signal, rw_ack_nack} {
                                    // Read request start   // request termination
    bins read_req_ack_before_stop    = ({2'b01, 1'b1} => {2'b10, 1'b0});
    bins read_req_nack_before_rstart = ({2'b01, 1'b1} => {2'b11, 1'b0});
  ...
endgroup : i2c_timing_param_cg

// Cover SCL stretch functionality in Host and Target modes
covergroup i2c_scl_stretch_cg(bit[15:0] FIFO_SIZE) with function sample(
  bit host_mode,
  bit intr_stretch_timeout,
  bit host_timeout_ctrl_en,
  bit intr_tx_stretch,
  bit intr_acq_stretch,
  uint acq_fifo_size,
  uint tx_fifo_size
);
  /////////////////////////////////////////
  // CLOCK STRETCHING : DUT -> HOST_MODE //
  /////////////////////////////////////////

  // Stretch detected if cio_scl_en_o is not asserted but still cio_scl_i low which indicates
  // target device is stretching the clock, if the number of cycles SCL is stretched exceeds
  // a timeout value intr_stretch_timeout is raised
  cp_host_mode_stretch : coverpoint intr_stretch_timeout iff (
      host_mode && host_timeout_ctrl_en){
    bins stretch = {1};
    ignore_bins unused = {0};
  }

  ///////////////////////////////////////////
  // CLOCK STRETCHING : DUT -> TARGET_MODE //
  ///////////////////////////////////////////

  // Target mode SCL stretch due to three scenarios
  // 1. ACQ full, can be an Address or Write data byte, both indicated by intr_acq_stretch
  // 2. During Read transaction, if TX FIFO is empty and ACQ FIFO has read transaction, indicated
  //    by intr_tx_stretch
  // 3. For a Read transaction, if ACQ FIFO has more than one entry, indicated by intr_tx_stretch
  cp_acq_fifo_size : coverpoint acq_fifo_size {
    bins empty = {0};

## scl_00_module_i2c.txt

  ...
CITE: module i2c (1) (rtl/i2c.sv:8-128)
TYPE: rtl
----------------------------------------------------------------------
module i2c
  import i2c_reg_pkg::*;
#(
  parameter logic [NumAlerts-1:0]           AlertAsyncOn              = {NumAlerts{1'b1}},
  // Number of cycles a differential skew is tolerated on the alert signal
  ...

  // Generic IO
  input                     cio_scl_i,
  output logic              cio_scl_o,
  output logic              cio_scl_en_o,
  input                     cio_sda_i,
  output logic              cio_sda_o,
  ...
  output logic              intr_rx_overflow_o,
  output logic              intr_controller_halt_o,
  output logic              intr_scl_interference_o,
  output logic              intr_sda_interference_o,
  output logic              intr_stretch_timeout_o,
  ...
  end

  logic scl_int;
  logic sda_int;

  ...
    .hw2reg,

    .scl_i(cio_scl_i),
    .scl_o(scl_int),
    .sda_i(cio_sda_i),
    .sda_o(sda_int),

## scl_01_module_i2c.txt

  ...
CITE: module i2c (2) (rtl/i2c.sv:103-184)
TYPE: rtl
----------------------------------------------------------------------
.alert_state_o (               ),
      .alert_rx_i    ( alert_rx_i[i] ),
      .alert_tx_o    ( alert_tx_o[i] )
    );
  end

  logic scl_int;
  logic sda_int;

  ...
    .hw2reg,

    .scl_i(cio_scl_i),
    .scl_o(scl_int),
    .sda_i(cio_sda_i),
    .sda_o(sda_int),
  ...
    .intr_rx_overflow_o,
    .intr_controller_halt_o,
    .intr_scl_interference_o,
    .intr_sda_interference_o,
    .intr_stretch_timeout_o,
  ...
  // The output, when enabled, should only assert low.

  assign cio_scl_o = 1'b0;
  assign cio_sda_o = 1'b0;

  assign cio_scl_en_o = ~scl_int;
  assign cio_sda_en_o = ~sda_int;

  ...
  `ASSERT_KNOWN(TlAReadyKnownO_A, tl_o.a_ready)
  `ASSERT_KNOWN(AlertKnownO_A, alert_tx_o)
  `ASSERT_KNOWN(CioSclKnownO_A, cio_scl_o)
  `ASSERT_KNOWN(CioSclEnKnownO_A, cio_scl_en_o)
  `ASSERT_KNOWN(CioSdaKnownO_A, cio_sda_o)
  `ASSERT_KNOWN(CioSdaEnKnownO_A, cio_sda_en_o)
  ...
  `ASSERT_KNOWN(IntrRxOflwKnownO_A, intr_rx_overflow_o)
  `ASSERT_KNOWN(IntrControllerHaltKnownO_A, intr_controller_halt_o)
  `ASSERT_KNOWN(IntrSclInterfKnownO_A, intr_scl_interference_o)
  `ASSERT_KNOWN(IntrSdaInterfKnownO_A, intr_sda_interference_o)
  `ASSERT_KNOWN(IntrStretchTimeoutKnownO_A, intr_stretch_timeout_o)

## scl_02_FSM_control_of_SCL_and_SDA.txt

CITE: Theory of Operation > Application Notes > FSM control of SCL and SDA (doc/theory_of_operation.md:582-594)
TYPE: spec
----------------------------------------------------------------------
### FSM control of SCL and SDA

SCL and SDA are generated through the internal state machine of the controller and target modules.
Since SCL is directly decoded from the states, it can have short glitches during transition which the external target may be sensitive to if it is not using an over-sampling scheme.
To counter this, the SCL and SDA outputs from the internal state machine are flopped before they are emitted.

This adds a one cycle module clock delay to both signals.
If the module clock is sufficiently faster than I<sup>2</sup>C line speeds (for example 24MHz), this is not an issue.
However if the line speeds and the module clock speeds become very close (2x), the 1 cycle delay may have an impact, as the internal state machine may mistakenly think it has sampled an SDA that has not yet been updated.

Therefore, it is recommended that the internal module clock frequency is much higher than the line speeds.
Another reason to have this higher internal clock frequency is that the timing parameters can be more accurately defined, which helps attain the desired I<sup>2</sup>C clock rate.
Since there are currently also a few cycles discrepancy between the specified timings and the actual ones (as described in the [Programmer's Guide](./programmers_guide.md#timing-parameter-tuning-algorithm)), it is recommended that the internal module clock frequency is at least 24x higher than the I<sup>2</sup>C line speeds.


## scl_03_i2c_controller_fsm.txt

  ...
CITE: module i2c_controller_fsm (1) (rtl/i2c_controller_fsm.sv:8-68)
TYPE: rtl
----------------------------------------------------------------------
module i2c_controller_fsm import i2c_pkg::*;
#(
  parameter int FifoDepth = 64,
  localparam int FifoDepthWidth = $clog2(FifoDepth+1)
) (
  input        clk_i,  // clock
  input        rst_ni, // active low reset

  input        scl_i,  // serial clock input from i2c bus
  output logic scl_o,  // serial clock output to i2c bus
  input        sda_i,  // serial data input from i2c bus
  output logic sda_o,  // serial data output to i2c bus
  input        bus_free_i,     // High if the bus is free for a new transmission
  output logic transmitting_o, // Controller is currently transmitting SDA

  input        host_enable_i,     // enable host functionality
  input        halt_controller_i, // Halt the controller FSM in Idle

  input                      fmt_fifo_rvalid_i, // indicates there is valid data in fmt_fifo
  input [FifoDepthWidth-1:0] fmt_fifo_depth_i,  // fmt_fifo_depth
  output logic               fmt_fifo_rready_o, // populates fmt_fifo
  input [7:0]                fmt_byte_i,        // byte in fmt_fifo to be sent to target
  input                      fmt_flag_start_before_i, // issue start before sending byte
  input                      fmt_flag_stop_after_i,   // issue stop after sending byte
  input                      fmt_flag_read_bytes_i,   // indicates byte is an number of reads
  input                      fmt_flag_read_continue_i,// host to send Ack to final byte read
  input                      fmt_flag_nak_ok_i,       // no Ack is expected
  input                      unhandled_unexp_nak_i,
  input                      unhandled_nak_timeout_i, // NACK handler timeout event not cleared

  output logic                     rx_fifo_wvalid_o, // high if there is valid data in rx_fifo
  ...
  output logic       host_idle_o,      // indicates the host is idle

  input [12:0] thigh_i,    // high period of the SCL in clock units
  input [12:0] tlow_i,     // low period of the SCL in clock units
  input [12:0] t_r_i,      // rise time of both SDA and SCL in clock units
  input [12:0] t_f_i,      // fall time of both SDA and SCL in clock units
  input [12:0] thd_sta_i,  // hold time for (repeated) START in clock units
  input [12:0] tsu_sta_i,  // setup time for repeated START in clock units
  input [12:0] tsu_sto_i,  // setup time for STOP in clock units
  input [12:0] thd_dat_i,  // data hold time in clock units
  input        sda_interference_i, // High when SCL is high and SDA doesn't match while transmitting
  input [29:0] stretch_timeout_i,  // max time target connected to this host may stretch the clock
  input        timeout_enable_i,   // assert if target stretches clock past max
  input [30:0] host_nack_handler_timeout_i, // Timeout threshold for unhandled Host-Mode 'nak' irq.
  input        host_nack_handler_timeout_en_i,

  output logic event_nak_o,              // target didn't Ack when expected
  output logic event_unhandled_nak_timeout_o, // SW didn't handle the NACK in time
  output logic event_arbitration_lost_o, // Lost arbitration after beginning a transaction
  output logic event_scl_interference_o, // other device forcing SCL low
  output logic event_stretch_timeout_o,  // target stretches clock past max time
  output logic event_sda_unstable_o,     // SDA is not constant during SCL pulse
  output logic event_cmd_complete_o      // Command is complete

## scl_09_Controller_Module.txt

CITE: Theory of Operation > Functional Description > Controller Module (1) (doc/theory_of_operation.md:40-79)
TYPE: spec
----------------------------------------------------------------------
### Controller Module

The Controller Module implements all mandatory controller features of the I<sup>2</sup>C protocol for multi-controller configurations, including clock synchronization and bus arbitration.
It also implements support for handling clock stretching.

The state-machine-controlled Controller Module allows for higher-speed operation with less frequent software interaction.
In this module, the I2C pins are controlled by the state machine, which in turn is controlled by a sequence of formatting indicators.
These indicators determine:

- The sequence of bytes which should be transmitted on the SDA and SCL pins.
- The periods between transmitted bytes when the state-machine should stop transmission and instead read back a fixed number of bytes.
- Which bytes should be preceded by a START symbol.
- Which bytes should be followed by a STOP symbol.

The format indicator consists of 13-bits.
That is of one single format byte (entered into the format FIFO through [`FDATA.FBYTE`](registers.md#fdata)), and five 1-bit flags (entered into the format FIFO through registers [`FDATA.READB`](registers.md#fdata), [`FDATA.RCONT`](registers.md#fdata), [`FDATA.START`](registers.md#fdata), [`FDATA.STOP`](registers.md#fdata) and [`FDATA.NAKOK`](registers.md#fdata))

The I2C Control Module reads each format indicator from the head of FMT_FIFO and processes them in turn.
If none of the flags are set for the format indicator, the I2C FSM simply transmits the format byte onto the SCL and SDA pins according to the specification, waits for acknowledgement, and then proceeds to the next format indicator.
The format flags modulate the behavior as follows:

- READB (corresponds to [`FDATA.READB`](registers.md#fdata)):
Signifies the format byte ([`FDATA.FBYTE`](registers.md#fdata)) should be treated as an unsigned number, R, and prompts the state machine to read R bytes from the target device.
Bytes read from the bus are inserted into the RX FIFO where they can be accessed by software.
A value of 0 is treated as a read of 256 bytes.
To read a larger byte stream, multiple 256-byte reads can be chained together using the RCONT flag.
- RCONT (corresponds to FIFO inputs [`FDATA.RCONT`](registers.md#fdata), only used with READB):
    - If RCONT is set, the format byte represents part of a longer sequence of reads, allowing for reads to be chained indefinitely.
    - The RCONT flag indicates the final byte returned with the current read should be responded to with an ACK, allowing the target to continue sending data.
    (Note that the first R-1 bytes read will still be acknowledged regardless of whether RCONT is asserted or not.)
- START (corresponds to [`FDATA.START`](registers.md#fdata), Ignored when used with READB):
Issue a START condition before transmitting the format byte on the bus.
This flag may also be used to issue a repeated start condition.
- STOP (corresponds to [`FDATA.STOP`](registers.md#fdata)):
Issue a STOP signal after processing this current entry in the FMT FIFO.
Note that this flag is not compatible with (READB & RCONT), and will cause bus conflicts.
- NAKOK (corresponds to [`FDATA.NAKOK`](registers.md#fdata), Not compatible with READB):
Typically every byte transmitted must also receive an ACK signal, and the IP will raise an exception if no ACK is received.
However, there are some I<sup>2</sup>C commands which do not require an ACK.
In those cases this flag should be asserted with FBYTE indicating no ACK is expected and no interrupt should be raised if the ACK is not received.


## scl_10_module_i2c_bind.txt

CITE: module i2c_bind (dv/sva/i2c_bind.sv:4-32)
TYPE: testbench
----------------------------------------------------------------------
module i2c_bind;

  bind i2c tlul_assert #(
    .EndpointType("Device")
  ) tlul_assert_device (
    .clk_i,
    .rst_ni,
    .h2d  (tl_i),
    .d2h  (tl_o)
  );

  bind i2c i2c_csr_assert_fpv i2c_csr_assert (
    .clk_i,
    .rst_ni,
    .h2d    (tl_i),
    .d2h    (tl_o)
  );

  bind i2c i2c_protocol_cov u_i2c_protocol_cov(
    .clk (clk_i),
    .rst_n (rst_ni),
    .scl (cio_scl_i),
    .sda (cio_sda_i),
    .intr_cmd_complete (intr_cmd_complete_o),
    .intr_tx_stretch   (intr_tx_stretch_o)
  );

endmodule


## scl_11_module_tb.txt

  ...
CITE: module tb (1) (dv/tb/tb.sv:5-122)
TYPE: testbench
----------------------------------------------------------------------
module tb;
  // dep packages
  import uvm_pkg::*;
  import dv_utils_pkg::*;
  import i2c_env_pkg::*;
  ...
  wire intr_rx_overflow;
  wire intr_controller_halt;
  wire intr_scl_interference;
  wire intr_sda_interference;
  wire intr_stretch_timeout;
  ...
  wire [NUM_MAX_INTERRUPTS-1:0] interrupts;

  wire cio_scl;
  wire cio_sda;
  wire cio_scl_en;
  wire cio_sda_en;

  ...
  tl_if tl_if(.clk(clk), .rst_n(rst_n));

  wire scl, sda;
  i2c_if i2c_if(
    .clk_i(clk),
    .rst_ni(rst_n),
    .scl_io(scl),
    .sda_io(sda)
  );
  ...
  // Model PAD behavior
  i2c_port_conv i2c_port_conv (
    .scl_oe_i(cio_scl_en),
    .sda_oe_i(cio_sda_en),
    .scl_o(cio_scl),
    .sda_o(cio_sda),
    .scl_io(scl),
    .sda_io(sda)
  );

  // Model external pull-up resistor
  assign (weak0, weak1) scl = 1'b1;
  assign (weak0, weak1) sda = 1'b1;

  ...
    .racl_error_o            (             ),

    .cio_scl_i               (cio_scl               ),
    .cio_scl_o               (/*hardcoded to 0*/    ),
    .cio_scl_en_o            (cio_scl_en            ),
    .cio_sda_i               (cio_sda               ),
    .cio_sda_o               (/*hardcoded to 0*/    ),
  ...
    .intr_rx_overflow_o      (intr_rx_overflow      ),
    .intr_controller_halt_o  (intr_controller_halt  ),
    .intr_scl_interference_o (intr_scl_interference ),
    .intr_sda_interference_o (intr_sda_interference ),
    .intr_stretch_timeout_o  (intr_stretch_timeout  ),

## scl_12_i2c_testplan.txt

  ...
CITE: i2c_testplan (9) (data/i2c_testplan.hjson:620-673)
TYPE: spec
----------------------------------------------------------------------
- Upon halting in response to observing a NACK, the CONTROLLER_EVENTS.NACK bit is set,
                and the 'controller_halt' interrupt is asserted.
              - Software clearing (W1C) the CONTROLLER_EVENTS CSR also deasserts the 'controller_halt'
                interrupt, and allows the FSM to continue the transfer.
              - Upon continuation, the next entry from the FMTFIFO is popped.
  ...
              - Randomize the HOST_NACK_HANDLER_TIMEOUT / 'controller_halt' handler latency, to allow
                the timeout behaviour to trigger.
              - Software should randomly disable the HOST_NACK_HANDLER_TIMEOUT mid-stretch, to disable
                the automatic stop generation.

  ...
              - Data validity continues to match expectation when software uses the 'controller_halt'
                interrupt to change up the dataflow.
              - During halt, the bus should have SCL asserted, SDA released.
              - If the 'controller_halt' interrupt is unhandled, after the HOST_NACK_HANDLER_TIMEOUT delay
                the Controller FSM should be observed returning to Idle, and a Stop condition should have
  ...
            - So long as there is space in the ACQ_FIFO, write data bytes will be ACK'd if the
              auto-decremeting ACK Counter (TARGET_ACK_CTRL.NBYTES) contains a positive value.
            - If the Auto ACK Counter is zero, the clock is stretched up to the timeout configured in
              TARGET_TIMEOUT_CTRL, if the timeout is enabled. If the timeout is reached (or is configured
              to zero), the pending write byte is NACK'd immediately.
            - While stretching, writes that set TARGET_ACK_CTRL.NACK cause the pending write byte to
              be NACK'd immediately.
            - While stretching, the pending write byte is visible in ACQ_FIFO_NEXT_DATA.
            - While stretching, writing a positive integer to the Auto ACK Counter causes the transfer
              to continue, ACK'ing the pending data byte.

  ...
            - Configure DUT/Agent to Target/Controller mode respectively, enable ACK control mode by
              setting CTRL.ACK_CTRL_EN to 1.
            - Generate write transfers, and allow the ACK Counter to reach 0 / timeout on stretch.
            - While stretching, sometimes write to the TARGET_ACK_CTRL.NACK bit to NACK immediately.
            - While stretching, sometimes write a new value to the ACK Counter to continue ACK'ing

## scl_13_i2c_testplan.txt

  ...
CITE: i2c_testplan (8) (data/i2c_testplan.hjson:565-624)
TYPE: spec
----------------------------------------------------------------------
- Ensure that the TARGET_EVENTS.TX_PENDING bit goes high for new reads when the
                TX_STRETCH_CTRL feature is enabled.
              - Ensure that the target holds SCL low and does not continue the transfer until the
                TARGET_EVENTS.TX_PENDING bit has cleared.
            '''
      stage: V2
      tests: ["i2c_target_tx_stretch_ctrl"]
    }
    {
      name: target_mode_nack_generation
      desc: '''
            Test Target-Mode automatic NACK generation, particularly around hardware features
            such as:
              - NACK when ACQFIFO is full.
              - NACK when TARGET_TIMEOUT_CTRL threshold has elapsed.
                - The timeout is measured against the cumulative stretching time within a single
                  transaction. This accumulation resets at the end of the current transaction.
                - All further bytes are NACK'd unconditionally, awaiting the end of the transaction.
              - ACQDATA.{NACK,NACKSTART,NACKSTOP} is correctly recorded in the ACQFIFO.
              - TARGET_NACK_COUNT recording the number of NACK'd bytes.
              - NACK on address-byte from stretch-timeout (CTRL.NACK_ADDR_AFTER_TIMEOUT)

            Stimulus
              - Configure DUT/Agent to Target/Host mode respectively.
              - Elicit clock stretching by
                - Allowing the ACQFIFO to become full
                - (reads) starving the TXFIFO for data
              - Only read the ACQFIFO when it is full, possibly adding extra delays so
                that new transactions while full will be automatically NACK'd

            Checking:
              - Check *all* bytes are NACK'd when the ACQFIFO is full.
                - Address bytes are an exception, as they may/may not be be NACK'd depending
                  on the configuration of CTRL.NACK_ADDR_AFTER_TIMEOUT.
              - Check that NACKs are generated when the clock is stretched past the threshold
                configured in TARGET_TIMEOUT_CTRL.
                - Check that ACQDATA.NACK_STOP is set in this case.
              - Check that ACQDATA.{NACK,NACKSTART} are set correctly when automatic NACKs have
                space to add a new entry to the ACQFIFO.
              - Check that ACQDATA.ABYTE contains the NACKd byte when automatic NACKs have space
                to add a new entry to the ACQFIFO.
              - Readback TARGET_NACK_COUNT to check that number of NACK'd bytes matches the
                number observed by the Agent.
            '''
      stage: V2
      tests: ["i2c_target_nack_acqfull", "i2c_target_nack_acqfull_addr", "i2c_target_nack_txstretch"]
    }
    {
      name: host_mode_halt_on_nak
      desc: '''
            Test that the Halt-on-NACK feature operates correctly. This functionality is in-effect
            when a Target NACKs a byte during a DUT-Controller Write Transfer, and the Byte-Formatted
            FSM halts awaiting software to intervene.
              - The active transaction should be halted whenever a NACK is observed (except if the
                FMTFIFO entry had the NAKOK bit set).
              - Upon halting in response to observing a NACK, the CONTROLLER_EVENTS.NACK bit is set,
                and the 'controller_halt' interrupt is asserted.
              - Software clearing (W1C) the CONTROLLER_EVENTS CSR also deasserts the 'controller_halt'

## scl_16_i2c_glitch_vseq.txt

  ...
CITE: file i2c_glitch_vseq (1) (dv/env/seq_lib/i2c_glitch_vseq.sv:1-71)
TYPE: testbench
----------------------------------------------------------------------
// Copyright lowRISC contributors (OpenTitan project).
// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

// Sequence that forces internal variables, triggering internal FSM state transition to
// AcquireStart or Idle states
// Check if the state transitions are as expected
// Check if DUT is behaving as expected after glitch using a basic transaction
class i2c_glitch_vseq extends i2c_target_smoke_vseq;

  `uvm_object_utils(i2c_glitch_vseq)
  `uvm_object_new
  // Number of cycles sequence wait before all of the address states are executed
  ...
  // Number of cycles sequence wait before all of the read states are executed
  parameter uint READ_STATE_WAIT_TIMEOUT_CYCLES = 40;
  // Period of SCL clock depending on timing parameters
  uint scl_period;

  // Variable used to detect start internally
  ...
    // Target function sends ack to external host
    AcquireAckWait, AcquireAckSetup, AcquireAckPulse, AcquireAckHold,
    // Target function clock stretch handling.
    StretchAddrAck, StretchAddrAckSetup, StretchAddr,
    StretchTx, StretchTxSetup,
    StretchAcqFull, StretchAcqSetup
  } state_e;

  // initialize the states in which glitch is to be introduced
  // Ignore state transitions covered in other testcases
  // WaitForStop -> Idle and WaitForStop -> AcquireStart
  // TransmitAckPulse -> Idle and TransmitAckPulse -> AcquireStart
  // AcquireByte -> Idle and AcquireByte -> AcquireStart
  // StretchAcqSetup, StretchAddrAck, and StretchAddrAckSetup are also invalid start states, as a
  // control symbol is impossible in these states.
  state_e read_states[]  = '{TransmitWait, TransmitSetup, TransmitPulse, TransmitHold, TransmitAck,
                            TransmitAckPulse, StretchTx, StretchTxSetup};
  state_e write_states[] = '{AcquireAckWait, AcquireAckSetup, AcquireAckPulse, AcquireAckHold,
                             StretchAcqFull};
  state_e addr_states[]  = '{StretchAddr, AddrAckWait, AddrAckSetup, AddrAckPulse, AddrAckHold};
  // AddrAckSetup is here because SCL and SDA can change simultaneously,
  // leading to failures after the modeled CDC random insertion delay.
  state_e scl_high_states[]  = '{TransmitPulse, AcquireAckPulse, AddrAckSetup, AddrAckPulse};

  // Common steps for DUT initialization

## scl_17_i2c_protocol_cov.txt

  ...
CITE: module i2c_protocol_cov (2) (dv/sva/i2c_protocol_cov.sv:120-177)
TYPE: testbench
----------------------------------------------------------------------
// bus_state_d == Start -> Detected a Start condition, and are waiting for the next
//                         bus event. In this case, we are waiting for the next posedge of scl, at
//                         which point we sample sda as the first bit of the address and move to the
//                         'Addr' state.
// bus_state_d == Stop -> Detected a Stop condition, 'bus_state_d' will be reset to Idle to make sure
//                        further requests are sampled.
// bus_state_d == Addr -> Sample Address data bytes on every posedge_scl() until complete address is
//                        captured.
// bus_state_d == Read -> Detected a 'Read' event. ('sda' == '1' on posedge_scl() after
//                        all 7 addr bits). We are now waiting for the next posedge_scl() event,
//                        which would represent an ACK or NACK. Upon observing an ACK 'bus_state_d'
//                        will be updated to ReadAddrACK else Idle.
// bus_state_d == Write -> Detected a 'Write' event. ('sda' == '0' on posedge_scl() after
//                         all 7 addr bits). We are now waiting for the next posedge_scl() event,
//                         which would represent an ACK or NACK. Upon observing an ACK 'bus_state_d'
//                         will be updated to WriteAddrACK else Idle.
  ...
// bus_state_d == ReadAddrACK -> Detected a ACK response for Read Address byte and 'bus_state_d' will
//                               be updated to ReadData.
// bus_state_d == ReadData -> Sample read data bytes on every posedge_scl() until complete byte is
//                            captured.
// bus_state_d == WriteData -> Sample write data bytes on every posedge_scl() until complete byte is
//                             captured.
// bus_state_d == ReadDataACK -> Detected a ACK response for Read data byte and 'bus_state_d'
  ...
//                                state unless Start or Stop condition is detected
//////////////////////////////////
  always@(scl or sda or scl_q or sda_q) begin
    if(!rst_n) begin
      bus_state_d = Idle;

## scl_14_i2c_bus_monitor.txt

  ...
CITE: module i2c_bus_monitor (2) (rtl/i2c_bus_monitor.sv:87-180)
TYPE: rtl
----------------------------------------------------------------------
ctrl_det_count <= ctrl_det_count + 1'b1;
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
  ...
    end else if (start_det_trigger) begin
      start_det_pending <= 1'b1;
    end else if (!monitor_enable || !scl_i || start_det || stop_det_trigger) begin
      start_det_pending <= 1'b0;
    end
  ...
    end else if (stop_det_trigger) begin
      stop_det_pending <= 1'b1;
    end else if (!monitor_enable || !scl_i || stop_det || start_det_trigger) begin
      stop_det_pending <= 1'b0;
    end
  ...

  // (Repeated) Start condition detection by target
  assign start_det_trigger = monitor_enable && (scl_i_q && scl_i) & (sda_i_q && !sda_i);
  assign start_det = monitor_enable && start_det_pending && (ctrl_det_count >= 14'(thd_dat_i));
  assign start_detect_o = start_det;

  // Stop condition detection by target
  assign stop_det_trigger = monitor_enable && (scl_i_q && scl_i) & (!sda_i_q && sda_i);
  assign stop_det = monitor_enable && stop_det_pending && (ctrl_det_count >= 14'(thd_dat_i));
  assign stop_detect_o = stop_det;

  //
  // Bus timeout logic
  //

  // Detection of bus in a released state.
  logic bus_idling;
  assign bus_idling = scl_i && (sda_i == sda_i_q);

  logic [29:0] bus_release_cnt, bus_release_cnt_sel;
  logic bus_release_cnt_load, bus_release_cnt_dec;

  // bus_inactive_timeout_det is only high for the case where the bus release
  // counter reaches zero for bus idling, not the wait after a Stop condition.
  logic bus_inactive_timeout_det;

  logic bus_inactive_timeout_en;
  assign bus_inactive_timeout_en = (bus_inactive_timeout_i > '0);

  // bus_active_timeout latches high when SCL has been held low for too long.
  // This can be done intentionally or unintentionally, as the response for
  // target devices should be to abort the current transaction and release any
  // hold on the bus. Note that the bus doesn't immediately transition to
  // "free" status, since the controller can continue holding SCL low for some
  // time.
  logic bus_active_timeout_det_d, bus_active_timeout_det_q;
  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      bus_active_timeout_det_q <= 1'b0;
    end else begin
      bus_active_timeout_det_q <= bus_active_timeout_det_d;
    end
  end

  // Bus release counter.
  // Together with the FSM below, this counter detects bus timeouts and the end
  // of the bus free time following a Stop condition.
  always_ff @ (posedge clk_i or negedge rst_ni) begin : bus_idle
    if (!rst_ni) begin
      bus_release_cnt <= '0;
  ...
        // For the multi-controller case, wait until the bus isn't busy before
        // transmitting.
        bus_release_cnt <= 30'(bus_inactive_timeout_i);
      end
    end else if (bus_release_cnt_load) begin
  ...
    // Bus is currently free. Can transmit.
    StBusFree,
    // Bus is busy and not held with SCL high.
    StBusBusyLow,
    // Bus is currently busy, but SCL is held high.