"""cocotb smoke test for the simrun counter example (A1)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer


@cocotb.test()
async def counter_smoke(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.en_i.value = 1
    for _ in range(2):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.count_o.value) == 4, (
        f"count_o={int(dut.count_o.value)} expected=4")
    dut.en_i.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.count_o.value) == 4, (
        f"count_o={int(dut.count_o.value)} expected hold at 4")
