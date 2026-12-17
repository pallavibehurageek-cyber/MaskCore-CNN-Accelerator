# =====================================================================
# Gate-level, SDF-annotated power traces (glitches included)
# security_analyses/gls_sdf
# =====================================================================
# RTL --Yosys--> gates --OpenROAD--> placed, buffered, clock tree
#     --OpenSTA--> SDF delays + net capacitances --Icarus--> VCD with every
#     toggle and its time --gls_power.py--> traces/<run>.npz
# The .npz has the same keys as the RTL traces, so the existing TVLA /
# second-order / ADLA scripts read it unchanged (make analyses).
#
# Quick start (run from this folder)
#   make pdk                      download FreePDK45 (once)
#   make selftest                 does your Icarus apply SDF delays? (once)
#   make all BUILD=both           synth -> pnr -> sta -> sdf -> calib -> check
#
#   make glitch_all BUILD=both JOBS=8      <- ONE command for everything:
#        setup + check (if not done yet), then two runs of 40000 traces;
#        after each run's traces, its analyses:
#        1st-order TVLA, 2nd-order TVLA (univariate + bivariate), ADLA
#          run 1: ACTS=random (marginal model)   run 2: ACTS=fixed (inputs known)
#        traces  -> glitch_traces/glitch_complete_accelerator_<build>_<acts>[_null].npz
#        results -> glitch_outputs/glitch_complete_accelerator_<build>_<acts>[_null]/
#
#   Pieces: make glitch_traces (traces only), make glitch_analyses (analyses only)
#
#   make glitch_sensitivity_all BUILD=both  <- detection-sensitivity calibration of the
#        glitch analysis at all 40000 traces, fixed AND random activations:
#        first TVLA (1st order, 2nd univariate, 2nd bivariate) for both cases,
#        then ADLA for both cases (slow).
#        No new simulation: a leak of known size is planted in the existing traces.
#        results -> glitch_outputs/glitch_complete_accelerator_<build>_<acts>/sensitivity/
# Everything this folder writes has "glitch" in its name.
#
# BUILD = unprotected | arr | rq | both   (same four builds as ../protected)
# See README.md for every knob and for what each step checks.
# =====================================================================

# ---------------------------------------------------------------- knobs
# (override on the command line, e.g. make traces BUILD=both NTRACES=4000 JOBS=8)
# BUILD    unprotected | arr | rq | both
# ACTS     random = marginal model, fixed = attacker knows the inputs
# MODE     tvla = fixed vs random, null = fixed vs fixed
# NTRACES  total traces, split over JOBS parallel simulations
# CLK_NS   clock period in ns -- keep 10 (100 MHz) for real runs
# PNR      1 = OpenROAD netlist (realistic); 0 = raw Yosys netlist (NOT valid:
#          unbuffered, timing far off; only for testing the plumbing)
# SCOPE    rtl = same blocks as the RTL TVLA bench; all = whole chip
# BIN_PS   sub-cycle bin of E_fine in ps (0 = do not store E_fine).
#          500 ps = 20 bins per 10 ns cycle (40000 traces -> ~0.5 GB per file)
# VDD      supply of stdcells.lib (1.1 V)
# KEEP_VCD 1 = keep the (large) VCD files
# CHECK_N  traces used by 'make check'
# GLITCH_NTRACES  traces per run of glitch_all / glitch_traces (40000)
# PERM     ADLA permutations;  BIV_PERM  bivariate label shuffles (null of max|t|)
# BIV_MAXLAG  bivariate: largest cycle distance tested (empty = every pair)
# PROGRESS_S  seconds between progress lines on the terminal during a trace run
# SENS_PROXY     energies calibrated by glitch_sensitivity (P_tot,P_reg,P_comb)
# SENS_TRIALS    repeats per point for the t-tests;  SENS_AD_TRIALS  same for ADLA
# SENS_AD_PERM   label permutations per ADLA half threshold (as the main ADLA: PERM/2)
# SENS_PART      all | tvla | adla  (for make glitch_sensitivity)
# SENS_CYCLES    planting cycles, e.g. 31,91,125 (empty = one clean cycle per third)
BUILD     ?= both
ACTS      ?= random
MODE      ?= tvla
NTRACES   ?= 2000
JOBS      ?= 4
SEED      ?= 1
CLK_NS    ?= 10
PNR       ?= 1
SCOPE     ?= rtl
BIN_PS    ?= 500
VDD       ?= 1.1
KEEP_VCD  ?= 0
CHECK_N   ?= 2
GLITCH_NTRACES ?= 40000
CORE_UTIL ?= 50
WIRELOAD  ?= 5K_hvratio_1_1
PERM      ?= 500
PROGRESS_S ?= 120
BIV_PERM  ?= 100
BIV_MAXLAG ?=
SENS_PROXY     ?= P_tot,P_reg,P_comb
SENS_TRIALS    ?= 200
SENS_AD_TRIALS ?= 100
SENS_AD_PERM   ?= $(shell echo $$(( $(PERM) / 2 > 100 ? $(PERM) / 2 : 100 )))
SENS_CYCLES    ?=

# accelerator parameters: identical to ../protected/Makefile
ACC_N     := 8
ACC_ROWS  := 5
ACC_COLS  := 5
ACC_WAVES := 4
ACC_ACCW  := 19
ACC_MW    := 16
ACC_SW    := 6
ACC_BW    := 32
ACC_POOL  := 1
ACC_DOM_REG ?= 1
ACC_NRQ   ?= 1

# tools
YOSYS    ?= yosys
OPENROAD ?= openroad
STA      ?= sta
IVERILOG ?= iverilog
VVP      ?= vvp
PY       ?= python3
# line-buffered simulator output, so the per-job .sim.log files update live
LINEBUF  := $(shell command -v stdbuf >/dev/null 2>&1 && echo stdbuf -oL)

# ---------------------------------------------------------------- paths
HERE     := $(patsubst %/,%,$(abspath $(dir $(lastword $(MAKEFILE_LIST)))))
ROOT     := $(abspath $(HERE)/../..)
ACC_DIR  := $(ROOT)/protected_designs/complete_accelerator
UNP      := $(ROOT)/security_analyses/unprotected
USCRIPTS := $(UNP)/scripts
PSCRIPTS := $(ROOT)/security_analyses/protected/scripts
PDK_DIR  ?= $(HERE)/pdk/freepdk-45nm
LIB      := $(PDK_DIR)/stdcells.lib
CELL_V   := $(PDK_DIR)/stdcells.v
TECH_LEF := $(PDK_DIR)/rtk-tech.lef
CELL_LEF := $(PDK_DIR)/stdcells.lef
SCR      := $(HERE)/scripts
TB       := $(HERE)/tb/tb_tvla_accelerator_gls.sv
TSCALE   := $(HERE)/tb/timescale.v
BD       := $(HERE)/build/$(BUILD)
TR       := $(HERE)/glitch_traces
OUT      := $(HERE)/glitch_outputs
CLK_NS_R := $(strip $(CLK_NS)).0

ifneq ($(patsubst %/,%,$(abspath $(CURDIR))),$(HERE))
  $(error run make from $(HERE)  (or: make -C $(HERE) <target>))
endif

# ---------------------------------------------------------------- builds
A := $(ACC_DIR)
ACC_COMMON := $(A)/multiplier.sv $(A)/activation_unit.sv $(A)/maxpool_unit.sv \
              $(A)/address_generator.sv $(A)/load_controller.sv $(A)/sram_2p.sv \
              $(A)/scratchpad.sv $(A)/global_buffer.sv $(A)/bias_scale.sv
SRC_unprotected := $(A)/processing_element.sv $(A)/systolic_array.sv \
                   $(A)/partial_sum_accumulators.sv $(A)/requantization_block.sv $(A)/top.sv
SRC_arr  := $(A)/systolic_array_wmask_shared.sv $(A)/partial_sum_accumulators.sv \
            $(A)/requantization_block.sv $(A)/top_protected_arr_only.sv
SRC_rq   := $(A)/processing_element.sv $(A)/systolic_array.sv \
            $(A)/partial_sum_accumulators.sv $(A)/masking_gadgets.sv \
            $(A)/requantize_masked.sv $(A)/rq_share_server.sv $(A)/top_protected_rq_only.sv
SRC_both := $(A)/systolic_array_wmask_shared.sv $(A)/systolic_array_wmask_shares.sv \
            $(A)/psum_accum_masked.sv $(A)/masking_gadgets.sv $(A)/requantize_masked.sv \
            $(A)/rq_share_server.sv $(A)/top_protected.sv
TOP_unprotected := flexnn_top
TOP_arr  := flexnn_top_arr_masked
TOP_rq   := flexnn_top_rq_masked
TOP_both := flexnn_top_protected
DEF_unprotected :=
DEF_arr  := -DARR_ONLY
DEF_rq   := -DRQ_ONLY
DEF_both := -DPROT

TOP   := $(TOP_$(BUILD))
SRCS  := $(ACC_COMMON) $(SRC_$(BUILD))
DEF   := $(DEF_$(BUILD))
PARAMS_COMMON := N=$(ACC_N) ACCW=$(ACC_ACCW) ARRAY_ROWS=$(ACC_ROWS) ARRAY_COLS=$(ACC_COLS) \
                 WAVES=$(ACC_WAVES) MW=$(ACC_MW) SW=$(ACC_SW) BW=$(ACC_BW) POOL_LEN=$(ACC_POOL)
PARAMS_unprotected := $(PARAMS_COMMON)
PARAMS_arr  := $(PARAMS_COMMON)
PARAMS_rq   := $(PARAMS_COMMON) DOM_REG=$(ACC_DOM_REG) NRQ=$(ACC_NRQ)
PARAMS_both := $(PARAMS_COMMON) DOM_REG=$(ACC_DOM_REG) NRQ=$(ACC_NRQ)
TBP := tb_tvla_accelerator_gls
TB_PARAMS := -P$(TBP).N=$(ACC_N) -P$(TBP).ROWS=$(ACC_ROWS) -P$(TBP).COLS=$(ACC_COLS) \
             -P$(TBP).WAVES=$(ACC_WAVES) -P$(TBP).ACCW=$(ACC_ACCW) -P$(TBP).MW=$(ACC_MW) \
             -P$(TBP).SW=$(ACC_SW) -P$(TBP).BW=$(ACC_BW) -P$(TBP).POOL_LEN=$(ACC_POOL) \
             -P$(TBP).DOM_REG=$(ACC_DOM_REG) -P$(TBP).NRQ=$(ACC_NRQ) -P$(TBP).CLK_NS=$(CLK_NS_R)

# blocks kept as separate modules in synthesis: every net can be traced to its block
KEEP := global_buffer load_controller bias_scale scratchpad address_generator \
        systolic_array systolic_array_wmask_shared systolic_array_wmask_shares \
        psum_accum psum_accum_masked requantize rq_share_server \
        activation_unit maxpool_unit maxpool_unit_masked rng_bank

# power scope (regex on the driving cell's instance path). "rtl" = the blocks the
# RTL bench dumps (tb_tvla_accelerator.sv), incl. its DUMP_TAIL when ACTS=fixed
GP := g_post\[[0-9]+\]\.
SCOPE_unprotected := u_array/ u_psum_accum/ u_fl_gb/ u_load_ctrl/ $(GP)u_requant/
SCOPE_arr  := u_array/g_row u_array/g_shadow u_psum_accum/ u_fl_gb/ u_fl_gbm/ u_load_ctrl/ $(GP)u_requant/
SCOPE_rq   := u_array/ u_psum_accum/ u_fl_gb/ u_load_ctrl/ u_rqs/
SCOPE_both := u_array/g_row u_array/g_shadow u_psum_accum/ u_fl_gb/ u_fl_gbm/ u_load_ctrl/ u_rqs/
TAIL_unprotected := $(GP)u_act/ $(GP)u_pool/ g_of_spad
TAIL_arr  := $(GP)u_act/ $(GP)u_pool/ g_of_spad
TAIL_rq   := g_of_spad
TAIL_both := g_of_spad
ifeq ($(strip $(SCOPE)),all)
  SCOPE_ARGS :=
else
  SCOPE_ARGS := --scope $(foreach s,$(SCOPE_$(BUILD)) $(if $(filter fixed,$(strip $(ACTS))),$(TAIL_$(BUILD))),'$(s)')
endif

# netlist / parasitics used for the SDF
ifeq ($(strip $(PNR)),1)
  NETLIST := $(BD)/netlist_pnr.v
  SPEF    := $(BD)/pnr.spef
else
  NETLIST := $(BD)/netlist_synth.v
  SPEF    := none
endif

RUN   := glitch_complete_accelerator_$(BUILD)_$(strip $(ACTS))$(if $(filter null,$(strip $(MODE))),_null)
PM_SDF := gate-level FreePDK45, SDF delays: glitches included; switching + cell internal energy
PM_ZD  := gate-level FreePDK45, zero delay: no glitches (check reference only); switching + cell internal energy
NPER  := $(shell echo $$(( ( $(NTRACES) / $(JOBS) + 1 ) / 2 * 2 )))
JOBIDS := $(shell seq 0 $$(( $(JOBS) - 1 )))
JOB_NPZ := $(foreach j,$(JOBIDS),$(TR)/$(RUN)_j$(j).npz)

.PHONY: help pdk selftest all synth pnr sta sdf calib check traces analyses glitch_traces glitch_analyses glitch_all glitch_sensitivity glitch_sensitivity_tvla glitch_sensitivity_adla glitch_sensitivity_all clean_build clean_traces check_build check_passed
.SECONDARY:

help:
	@sed -n '2,/---- knobs/p' $(HERE)/Makefile | sed '$$d'

check_build:
	@test -n "$(TOP)" || { echo "  [FAIL] BUILD=$(BUILD): use unprotected, arr, rq or both"; exit 1; }
	@test -f $(LIB) || { echo "  [FAIL] $(LIB) missing: run 'make pdk' (or set PDK_DIR=...)"; exit 1; }

# ---------------------------------------------------------------- 0. PDK + self-test
pdk:
	@if [ -f $(LIB) ]; then echo "PDK already in $(PDK_DIR)"; else \
	  mkdir -p $(dir $(PDK_DIR)) && git clone --depth 1 https://github.com/mflowgen/freepdk-45nm.git $(PDK_DIR); fi

selftest:
	@test -f $(CELL_V) || { echo "  [FAIL] $(CELL_V) missing: run 'make pdk'"; exit 1; }
	bash $(HERE)/selftest/run.sh $(CELL_V)

all: synth $(if $(filter 1,$(strip $(PNR))),pnr) sta sdf calib check

# ---------------------------------------------------------------- 1. synthesis
synth: check_build $(BD)/netlist_synth.v
$(BD)/netlist_synth.v: $(SRCS) $(HERE)/synth/synth.tcl
	@mkdir -p $(BD)
	@echo "=== [$(BUILD)] yosys: RTL -> FreePDK45 gates"
	LIB=$(LIB) TOP=$(TOP) FILES="$(SRCS)" INCDIR=$(ACC_DIR) PARAMS="$(PARAMS_$(BUILD))" \
	KEEP="$(KEEP)" OUT=$@.tmp YOSYS_MAX_THREADS=1 \
	  $(YOSYS) -q -l $(BD)/yosys.log -c $(HERE)/synth/synth.tcl
	@if grep -q "removing const-x" $(BD)/yosys.log; then \
	  echo "  [FAIL] yosys removed memory lanes as constant-x (known Yosys issue): re-run"; exit 2; fi
	@sed -i -E 's/\b(input|output|inout|wire|reg) signed /\1 /' $@.tmp
	@mv $@.tmp $@
	@grep -A1 "Chip area for top module" $(BD)/yosys.log | head -1

# ---------------------------------------------------------------- 2. place + buffer + clock tree
pnr: check_build $(BD)/netlist_pnr.v
$(BD)/netlist_pnr.v: $(BD)/netlist_synth.v $(HERE)/pnr/pnr.tcl $(HERE)/pnr/gls.sdc
	@echo "=== [$(BUILD)] openroad: place, buffer, clock tree, timing repair"
	TECH_LEF=$(TECH_LEF) CELL_LEF=$(CELL_LEF) LIB=$(LIB) NETLIST_IN=$< TOP=$(TOP) \
	SDC=$(HERE)/pnr/gls.sdc CLK_NS=$(CLK_NS_R) OUT_DIR=$(BD) CORE_UTIL=$(CORE_UTIL) \
	  $(OPENROAD) -no_splash -exit -log $(BD)/openroad.log $(HERE)/pnr/pnr.tcl > /dev/null \
	  || { echo "  [FAIL] openroad -- last lines of $(BD)/openroad.log:"; tail -25 $(BD)/openroad.log; exit 1; }
	@grep -E "^(wns|tns)" $(BD)/pnr_timing.rpt || true

# ---------------------------------------------------------------- 3. delays + capacitances
sta: check_build $(BD)/delays.sdf
$(BD)/delays.sdf: $(NETLIST) $(HERE)/sta/sta.tcl $(SCR)/export_caps.tcl
	@echo "=== [$(BUILD)] opensta: timing check, SDF, net capacitances ($(if $(filter 1,$(strip $(PNR))),OpenROAD netlist + SPEF,RAW YOSYS NETLIST - not valid for results))"
	LIB=$(LIB) NETLIST=$(NETLIST) TOP=$(TOP) SPEF=$(SPEF) WIRELOAD=$(WIRELOAD) CLK_NS=$(CLK_NS_R) \
	SDF=$@ CAPS=$(BD)/caps.txt REPORT=$(BD)/sta_timing.rpt \
	  $(STA) -no_init -exit $(HERE)/sta/sta.tcl | tee $(BD)/sta.log | grep "^\[sta\]"

# ---------------------------------------------------------------- 4. SDF for Icarus + dump list
# delays_icarus.sdf + netlist_sim.v: Icarus-readable SDF, and the netlist with plain
# standard-cell instance names (Icarus cannot annotate names containing '.')
sdf: check_build $(BD)/delays_icarus.sdf $(BD)/dump_scopes.vh
$(BD)/delays_icarus.sdf: $(BD)/delays.sdf $(NETLIST) $(SCR)/sdf_for_icarus.py
	$(PY) $(SCR)/sdf_for_icarus.py $< $@ --netlist $(NETLIST) $(BD)/netlist_sim.v
$(BD)/netlist_sim.v: $(BD)/delays_icarus.sdf
$(BD)/dump_scopes.vh: $(NETLIST) $(SCR)/gen_dump.py
	$(PY) $(SCR)/gen_dump.py $(NETLIST) $(TOP) $(TBP).u_top $@

# ---------------------------------------------------------------- simulators
# RTL mode (calibration, reference outputs)
$(BD)/tb_rtl.vvp: $(SRCS) $(TB)
	@mkdir -p $(BD)
	$(IVERILOG) -g2012 -I $(UNP) -I $(ACC_DIR) $(DEF) $(TB_PARAMS) -o $@ $(SRCS) $(TB)
# gate level with SDF delays
$(BD)/tb_gls.vvp: $(BD)/netlist_sim.v $(BD)/delays_icarus.sdf $(BD)/dump_scopes.vh $(TB)
	@echo "=== [$(BUILD)] compiling the gate-level simulation (SDF)"
	$(IVERILOG) -g2012 -gspecify -I $(UNP) -I $(ACC_DIR) -I $(BD) $(DEF) -DGLS -DGLS_TOP=$(TOP) \
	  -DSDF_FILE=\"$(BD)/delays_icarus.sdf\" $(TB_PARAMS) -o $@ \
	  $(TSCALE) $(CELL_V) $(BD)/netlist_sim.v $(TB)
# gate level, zero delay (no glitches) -- reference for 'make check'
$(BD)/tb_gls_zd.vvp: $(BD)/netlist_sim.v $(BD)/dump_scopes.vh $(TB)
	$(IVERILOG) -g2012 -I $(UNP) -I $(ACC_DIR) -I $(BD) $(DEF) -DGLS -DNO_SDF -DGLS_TOP=$(TOP) \
	  $(TB_PARAMS) -o $@ $(TSCALE) $(CELL_V) $(BD)/netlist_sim.v $(TB)

# ---------------------------------------------------------------- 5. capture window (RTL)
calib: check_build $(BD)/capture.txt
$(BD)/capture.txt: $(BD)/tb_rtl.vvp
	@echo "=== [$(BUILD)] window calibration (RTL, as the RTL TVLA bench)"
	@mkdir -p $(BD)/calib
	$(VVP) -n $< +NTRACES=0 +SEED=$(SEED) +MODE=tvla +TVLA_TARGET=wt +TAG=calib +OUTDIR=$(BD)/calib \
	  | tee $(BD)/calib.log | grep "CAPTURE="
	@grep -o "CAPTURE=[0-9]*" $(BD)/calib.log | head -1 | cut -d= -f2 > $@
	@test -s $@ || { echo "  [FAIL] no CAPTURE in $(BD)/calib.log"; exit 1; }
	@echo "  capture window: $$(cat $@) cycles"

# ---------------------------------------------------------------- 6. check (before any trace run)
# CHECK_N traces three times, same stimulus: RTL, gate level zero delay, gate level + SDF.
#   outputs : gate level == RTL           (netlist is functionally right)
#   P_func  : SDF run == zero-delay run   (delays change WHEN things switch, not WHAT)
#   P_glitch: zero delay = 0, SDF > 0     (the glitches are really there)
check: check_build $(BD)/tb_rtl.vvp $(BD)/tb_gls.vvp $(BD)/tb_gls_zd.vvp $(BD)/capture.txt $(BD)/delays.sdf
	@mkdir -p $(BD)/check
	@rm -f $(BD)/check.pass
	@echo "=== [$(BUILD)] check: $(CHECK_N) traces in RTL, zero-delay GLS and SDF GLS"
	$(VVP) -n $(BD)/tb_rtl.vvp +NTRACES=$(CHECK_N) +SEED=$(SEED) +MODE=tvla +TVLA_TARGET=wt \
	  +TAG=rtl +OUTDIR=$(BD)/check +READOUT=1 > $(BD)/check/rtl.log
	$(VVP) -n $(BD)/tb_gls_zd.vvp +NTRACES=$(CHECK_N) +SEED=$(SEED) +MODE=tvla +TVLA_TARGET=wt \
	  +TAG=zd +OUTDIR=$(BD)/check +READOUT=1 +CAPTURE=$$(cat $(BD)/capture.txt) > $(BD)/check/zd.log
	$(VVP) -n $(BD)/tb_gls.vvp +NTRACES=$(CHECK_N) +SEED=$(SEED) +MODE=tvla +TVLA_TARGET=wt \
	  +TAG=sdf +OUTDIR=$(BD)/check +READOUT=1 +CAPTURE=$$(cat $(BD)/capture.txt) > $(BD)/check/sdf.log
	$(PY) $(SCR)/gls_power.py --vcd $(BD)/check/zd.vcd --meta $(BD)/check/zd.meta.csv \
	  --caps $(BD)/caps.txt --out $(BD)/check/zd.npz --vdd $(VDD) --bin-ps 0 --lib $(LIB) \
	  --clk-ns $(CLK_NS_R) --capture $$(cat $(BD)/capture.txt) --power-model "$(PM_ZD)"
	$(PY) $(SCR)/gls_power.py --vcd $(BD)/check/sdf.vcd --meta $(BD)/check/sdf.meta.csv \
	  --caps $(BD)/caps.txt --out $(BD)/check/sdf.npz --vdd $(VDD) --bin-ps 0 --lib $(LIB) \
	  --clk-ns $(CLK_NS_R) --capture $$(cat $(BD)/capture.txt) --power-model "$(PM_SDF)"
	$(PY) $(SCR)/check_gls.py $(BD)/check
	@rm -f $(BD)/check/*.vcd
	@touch $(BD)/check.pass

check_passed:
	@test -f $(BD)/check.pass || { echo "  [FAIL] run 'make check BUILD=$(BUILD)' first (it must PASS before any trace run)"; exit 1; }
	@if [ $(BD)/caps.txt -nt $(BD)/check.pass ] || [ $(SCR)/gls_power.py -nt $(BD)/check.pass ]; then \
	  echo "  [FAIL] capacitances or the energy model changed since the last check: run 'make check BUILD=$(BUILD)' again"; exit 1; fi

# ---------------------------------------------------------------- 7. traces
# One run (one MODE / ACTS). The simulator writes its VCD into a named pipe and
# gls_power.py reads it at the same time: no VCD is stored (KEEP_VCD=1 keeps it).
traces: check_build check_passed $(BD)/tb_gls.vvp $(BD)/capture.txt
	@mkdir -p $(TR)
	@echo "=== [$(BUILD)] $(RUN): $(JOBS) jobs x $(NPER) traces, CAPTURE=$$(cat $(BD)/capture.txt), scope=$(strip $(SCOPE)), GLITCHES INCLUDED"
	@rm -f $(TR)/$(RUN)_j*.progress
	@echo "  per-job logs: $(TR)/$(RUN)_j<N>.sim.log / .power.log ; progress every $(strip $(PROGRESS_S)) s"
	@t0=$$(date +%s); tot=$$(( $(NPER) * $(JOBS) )); \
	( while sleep $(PROGRESS_S); do \
	    n=0; for f in $(TR)/$(RUN)_j*.progress; do v=$$(cat "$$f" 2>/dev/null); \
	      case "$$v" in ''|*[!0-9]*) v=0;; esac; n=$$(( n + v )); done; \
	    fin=$$(ls $(TR)/$(RUN)_j*.npz 2>/dev/null | wc -l); el=$$(( $$(date +%s) - t0 )); \
	    if [ $$n -gt 0 ]; then eta=$$(( el * (tot - n) / n )); else eta=-1; fi; \
	    printf '  [progress %s] %s: %d / %d traces (%d.%d %%) | jobs finished %d / %d | elapsed %dh%02dm | ETA %s\n' \
	      "$$(date +%H:%M)" "$(RUN)" $$n $$tot $$(( 100 * n / tot )) $$(( 1000 * n / tot % 10 )) $$fin $(JOBS) \
	      $$(( el / 3600 )) $$(( el % 3600 / 60 )) \
	      "$$( [ $$eta -ge 0 ] && printf '%dh%02dm' $$(( eta / 3600 )) $$(( eta % 3600 / 60 )) || echo '--')"; \
	  done ) & mon=$$!; \
	$(MAKE) --no-print-directory -j$(JOBS) $(JOB_NPZ); st=$$?; \
	kill $$mon 2>/dev/null; wait $$mon 2>/dev/null; \
	el=$$(( $$(date +%s) - t0 )); \
	if [ $$st -ne 0 ]; then echo "  [FAIL] $(RUN): a job failed (see the [FAIL] line above and its logs)"; exit $$st; fi; \
	printf '  [done] %s: %d traces in %dh%02dm\n' "$(RUN)" $$tot $$(( el / 3600 )) $$(( el % 3600 / 60 ))
	@rm -f $(TR)/$(RUN)_j*.progress
	$(PY) $(SCR)/merge_npz.py $(TR)/$(RUN).npz $(JOB_NPZ)
	@rm -f $(JOB_NPZ)
	@echo "  -> $(TR)/$(RUN).npz"

$(TR)/$(RUN)_j%.npz: $(BD)/tb_gls.vvp $(BD)/capture.txt
	@set -e; v=$(TR)/$(RUN)_j$*.vcd; rm -f $$v; \
	SIM="$(LINEBUF) $(VVP) -n $(BD)/tb_gls.vvp +NTRACES=$(NPER) +SEED=$(SEED) +JOB=$* +MODE=$(strip $(MODE)) \
	     +TVLA_TARGET=wt +ACTS=$(strip $(ACTS)) +TAG=$(RUN)_j$* +OUTDIR=$(TR) +CAPTURE=$$(cat $(BD)/capture.txt)"; \
	POW="$(PY) $(SCR)/gls_power.py --vcd $$v --meta $(TR)/$(RUN)_j$*.meta.csv --caps $(BD)/caps.txt \
	     --out $@ --clk-ns $(CLK_NS_R) --capture $$(cat $(BD)/capture.txt) --vdd $(VDD) \
	     --bin-ps $(BIN_PS) --lib $(LIB) --power-model '$(PM_SDF)' --progress $(TR)/$(RUN)_j$*.progress $(SCOPE_ARGS)"; \
	echo "  job $*: $(NPER) traces"; \
	if [ "$(KEEP_VCD)" = "1" ]; then \
	  $$SIM > $(TR)/$(RUN)_j$*.sim.log; \
	  eval $$POW > $(TR)/$(RUN)_j$*.power.log; \
	else \
	  mkfifo $$v; \
	  eval $$POW > $(TR)/$(RUN)_j$*.power.log 2>&1 & pid=$$!; \
	  if ! $$SIM > $(TR)/$(RUN)_j$*.sim.log; then kill $$pid 2>/dev/null; rm -f $$v; \
	    echo "  [FAIL] job $*: simulation failed, see $(TR)/$(RUN)_j$*.sim.log"; exit 1; fi; \
	  if ! wait $$pid; then rm -f $$v; \
	    echo "  [FAIL] job $*: trace building failed, see $(TR)/$(RUN)_j$*.power.log"; exit 1; fi; \
	  rm -f $$v; \
	fi; \
	echo "  job $* finished: $$(grep -o 'glitch energy [0-9.]* %' $(TR)/$(RUN)_j$*.power.log) of P_tot"

# The two runs in one go: MODE=tvla ACTS=random (marginal model), then
# MODE=tvla ACTS=fixed (attacker knows the inputs). (Null test on its own:
# make traces MODE=null ACTS=random NTRACES=..., then make analyses MODE=null ACTS=random)
glitch_traces: check_build check_passed
	@echo "=== [$(BUILD)] glitch traces: 2 runs x $(GLITCH_NTRACES) traces, $(JOBS) parallel jobs"
	$(MAKE) --no-print-directory traces MODE=tvla ACTS=random NTRACES=$(GLITCH_NTRACES)
	$(MAKE) --no-print-directory traces MODE=tvla ACTS=fixed  NTRACES=$(GLITCH_NTRACES)
	@echo "=== done: $(TR)/glitch_complete_accelerator_$(BUILD)_random.npz"
	@echo "          $(TR)/glitch_complete_accelerator_$(BUILD)_fixed.npz"

# ---------------------------------------------------------------- 8. analyses
# Your scripts, called as acc_build / acc_biv in ../protected/Makefile, on ONE run:
#   1st-order TVLA                      (unprotected/scripts/run_tvla.py)
#   2nd-order TVLA univariate+bivariate (protected/scripts/run_tvla_second_order.py)
#   ADLA                                (unprotected/scripts/run_adla.py)
# Kept plots: t-statistic (1st, 2nd univariate), bivariate heatmap + max-|t|-per-cycle,
# ADLA statistic -- as acc_build. CSV summaries are kept next to them.
#   cycle-by-cycle log                  (scripts/cycle_report.py)
# Output: glitch_outputs/<run>/{1st_order_tvla, 2nd_order_tvla, adla, cycle_log}/
NAME = for pair in t:t-statistic mean:mean-power-trace var:variance-trace ttd:time-to-detection; do \
  for sep in _ __; do f=$(1)$$sep$${pair%%:*}.png; [ -f $$f ] && mv $$f $(1)__$${pair\#*:}.png; done; done; true
NAME_AD = for pair in adla:statistic adla_vs_tvla:vs-tvla-comparison adla_ttd:time-to-detection; do \
  f=$(1)_$${pair%%:*}.png; [ -f $$f ] && mv $$f $(1)__adla__$${pair\#*:}.png; done; true

AO  := $(OUT)/$(RUN)
AC  := $(AO)/cycle_log
A1  := $(AO)/1st_order_tvla
A2  := $(AO)/2nd_order_tvla
AA  := $(AO)/adla
P1  := $(A1)/$(RUN)__target-wt__1st-order
P2  := $(A2)/$(RUN)__target-wt__2nd-order
PA  := $(AA)/$(RUN)__target-wt
ISNULL := $(filter null,$(strip $(MODE)))
BIV_ARGS = --bivariate --biv-perm $(BIV_PERM) $(if $(strip $(BIV_MAXLAG)),--max-lag $(BIV_MAXLAG),)

analyses:
	@test -f $(TR)/$(RUN).npz || { echo "  [FAIL] $(TR)/$(RUN).npz missing: run the traces first"; exit 1; }
	@mkdir -p $(A1) $(A2) $(AA) $(AC)
	@echo "=== [$(BUILD)] analyses of $(RUN)  (GLITCHES INCLUDED)"
	@# ---- capture-window check (warning only): last 3 cycles must be idle ----
	-$(PY) $(PSCRIPTS)/check_capture_idle.py --npz $(TR)/$(RUN).npz --idle 3
	@# ---- 1st-order TVLA ----
	cd $(USCRIPTS) && $(PY) run_tvla.py --npz $(TR)/$(RUN).npz $(if $(ISNULL),--null) \
	  --plot $(P1)_ --csv $(A1)/$(RUN)__1st-order_summary.csv
	@$(call NAME,$(P1))
	@find $(A1) -type f -name '*.png' ! -name '*t-statistic.png' -delete
	@# ---- 2nd-order TVLA: univariate + bivariate ----
	$(PY) $(PSCRIPTS)/run_tvla_second_order.py --npz $(TR)/$(RUN).npz $(if $(ISNULL),--null,--compare) \
	  $(BIV_ARGS) --plot $(P2) --biv-plot $(P2) --csv $(A2)/$(RUN)__2nd-order_summary.csv
	@$(call NAME,$(P2))
	@find $(A2) -type f -name '*.png' ! -name '*t-statistic.png' ! -name '*bivariate*' -delete
	@# ---- ADLA ----
	cd $(USCRIPTS) && $(PY) run_adla.py --npz $(TR)/$(RUN).npz $(if $(ISNULL),--null,--compare) \
	  --perm $(PERM) --plot $(PA) --csv $(AA)/$(RUN)__adla_summary.csv
	@$(call NAME_AD,$(PA))
	@find $(AA) -type f -name '*.png' ! -name '*adla__statistic.png' -delete
	@# ---- cycle-by-cycle log: per cycle and per block, to find where/why it leaks ----
	$(PY) $(SCR)/cycle_report.py --npz $(TR)/$(RUN).npz --out $(AC)/$(RUN) $(if $(ISNULL),--null)
	@echo "  -> $(AO)/"

# the analyses of the two glitch_traces runs
glitch_analyses:
	$(MAKE) --no-print-directory analyses MODE=tvla ACTS=random
	$(MAKE) --no-print-directory analyses MODE=tvla ACTS=fixed

# ---------------------------------------------------------------- 8b. detection sensitivity
# make glitch_sensitivity_all BUILD=both
#   1. TVLA part, random activations   (1st order, 2nd univariate, 2nd bivariate)  fast
#   2. TVLA part, fixed activations
#   3. ADLA part, random activations   slow (permutation thresholds)
#   4. ADLA part, fixed activations
#   so all TVLA results and plots are on disk before ADLA starts.
# One run / one part:  make glitch_sensitivity BUILD=both ACTS=random|fixed SENS_PART=tvla|adla|all
#   make glitch_sensitivity_tvla   steps 1-2 only;   make glitch_sensitivity_adla   steps 3-4 only
# Same calibration as ../protected (acc_sensitivity, calibrate_sensitivity.py), on the glitch
# traces, at ONE trace count: all traces of the run (40000 = 20000 fixed + 20000 random).
# A synthetic leak of known size is planted at clean cycles (no new simulation) and the
# exact detection rule of the main analysis is run on it many times:
#   1st-order TVLA (mean shift, Hamming-distance, spread over 1/2/4/8 cycles, pitfall),
#   2nd-order univariate (variance leak), 2nd-order bivariate (two-cycle leak), ADLA.
# Output: glitch_outputs/<run>/sensitivity/
#   TVLA part: 6 plots per energy + <run>__sensitivity_tvla_{summary,curves}.csv + _tvla_log.txt
#   ADLA part: 1 plot per energy  + <run>__sensitivity_adla_{summary,curves}.csv + _adla_log.txt
SENS_PART ?= all
SO := $(AO)/sensitivity
SENS_SFX = $(if $(filter all,$(strip $(SENS_PART))),,_$(strip $(SENS_PART)))
glitch_sensitivity:
	@test -f $(TR)/$(RUN).npz || { echo "  [FAIL] $(TR)/$(RUN).npz missing: run the traces first"; exit 1; }
	@test -n "$(filter all tvla adla,$(strip $(SENS_PART)))" || { echo "  [FAIL] SENS_PART=$(SENS_PART): use all, tvla or adla"; exit 1; }
	@mkdir -p $(SO)
	@echo "=== [$(BUILD)] detection sensitivity ($(SENS_PART)) of $(RUN)  (GLITCHES INCLUDED)"
	$(LINEBUF) $(PY) $(SCR)/glitch_sensitivity.py --npz $(TR)/$(RUN).npz --out $(SO) --part $(SENS_PART) \
	  --proxies $(SENS_PROXY) --trials $(SENS_TRIALS) --ad-trials $(SENS_AD_TRIALS) \
	  --ad-perm $(SENS_AD_PERM) --seed $(SEED) $(if $(strip $(SENS_CYCLES)),--cycles $(SENS_CYCLES)) \
	  | tee $(SO)/$(RUN)__sensitivity$(SENS_SFX)_log.txt
	@echo "  -> $(SO)/"

glitch_sensitivity_tvla:
	$(PY) $(SCR)/glitch_sensitivity.py --self-test
	@for a in random fixed; do \
	  $(MAKE) --no-print-directory glitch_sensitivity MODE=tvla ACTS=$$a SENS_PART=tvla || exit 1; done

glitch_sensitivity_adla:
	@for a in random fixed; do \
	  $(MAKE) --no-print-directory glitch_sensitivity MODE=tvla ACTS=$$a SENS_PART=adla || exit 1; done

glitch_sensitivity_all:
	$(MAKE) --no-print-directory glitch_sensitivity_tvla
	@echo "=== TVLA sensitivity done for both cases; now ADLA (slow)"
	$(MAKE) --no-print-directory glitch_sensitivity_adla

# ---------------------------------------------------------------- 9. EVERYTHING
# make glitch_all BUILD=both JOBS=<cores>
#   setup (synth -> pnr -> sta -> sdf -> calib -> check) if 'make check' has not passed yet,
#   then for each run: traces, then its analyses (results of a run appear as soon
#   as that run is done):
#     1. tvla        MODE=tvla ACTS=random   (marginal model)
#     2. tvla        MODE=tvla ACTS=fixed    (attacker knows the inputs)
#   GLITCH_NTRACES traces per run (40000).
glitch_all: check_build
	@test -f $(BD)/check.pass || $(MAKE) --no-print-directory all
	@for run in "tvla random" "tvla fixed"; do \
	  set -- $$run; \
	  echo "=== [$(BUILD)] glitch_all: MODE=$$1 ACTS=$$2, $(GLITCH_NTRACES) traces"; \
	  $(MAKE) --no-print-directory traces   MODE=$$1 ACTS=$$2 NTRACES=$(GLITCH_NTRACES) || exit 1; \
	  $(MAKE) --no-print-directory analyses MODE=$$1 ACTS=$$2 || exit 1; \
	done
	@echo "=== glitch_all done. Traces: $(TR)/   Results: $(OUT)/glitch_complete_accelerator_$(BUILD)_*/"

# ---------------------------------------------------------------- cleaning
clean_build:
	rm -rf $(BD)
clean_traces:
	rm -f $(TR)/$(RUN)*