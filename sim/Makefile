# Convenience wrappers. Prefer: cd repo && PYTHONPATH=src python3 -m opensim.cli ...
REPO := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
export PYTHONPATH := $(REPO)/src
TEST ?= test_addr_ack
PYTHON ?= python3

.PHONY: env compile run regress autotb autofix wave-help

env:
	cd $(REPO) && $(PYTHON) -m opensim.cli env

compile:
	cd $(REPO) && $(PYTHON) -m opensim.cli compile --test $(TEST) $(if $(TRACE),--trace,)

run:
	cd $(REPO) && $(PYTHON) -m opensim.cli run --test $(TEST) $(if $(TRACE),--trace,)

regress:
	cd $(REPO) && $(PYTHON) -m opensim.cli regress

autotb:
	cd $(REPO) && $(PYTHON) -m opensim.cli autotb --no-llm

autofix:
	cd $(REPO) && $(PYTHON) -m opensim.cli autofix --repair scripted

wave-help:
	@echo "Enable a VCD and extract text: make TRACE=1 run TEST=$(TEST)"
	@echo "Then: PYTHONPATH=$(REPO)/src $(PYTHON) -m opensim.cli wave-extract --vcd sim/work/out/tb_.../trace.vcd --out /tmp/wave.txt"

.PHONY: closed-loop
closed-loop:
	cd $(REPO) && $(PYTHON) -m opensim.cli closed-loop
