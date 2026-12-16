# gls_sdf — glitch-aware power traces from gate-level simulation

This folder turns the complete accelerator into **power traces that include glitches**.
Everything it writes has **`glitch`** in its name (`glitch_traces/`, `glitch_outputs/`,
`glitch_complete_accelerator_*.npz`), so it can never be mixed up with the RTL traces.
Every `.npz` also stores `power_model = "gate-level FreePDK45, SDF delays: glitches included"`.

**One command does everything** — traces AND analyses:

```bash
make glitch_all BUILD=both JOBS=8
```

1. setup + `make check`, only if `make check` has not passed yet for this build
2. for each run, in this order — **null test first** — its 40 000 traces, then its analyses:

   | run | traces | analyses |
   |---|---|---|
   | 1 | `MODE=tvla ACTS=random` (marginal model) | 1st-order TVLA, 2nd-order TVLA univariate + bivariate, ADLA |
   | 2 | `MODE=tvla ACTS=fixed` (attacker knows the inputs) | same |

   A null test is no longer part of `glitch_all`; run it on its own if needed:
   `make traces MODE=null ACTS=random NTRACES=...` then `make analyses MODE=null ACTS=random`.

   If anything fails, it stops there. A run's results appear as soon as that run is done.

The analyses are your own scripts, called exactly as `acc_build` / `acc_biv` in
`../protected/Makefile` call them (`run_tvla.py`, `run_tvla_second_order.py --bivariate`,
`run_adla.py`); the `.npz` has the same keys as the RTL traces.

If you only want one half: `make glitch_traces` (traces only, nothing analysed) or
`make glitch_analyses` (analyses only, of traces that already exist).

```
RTL ──Yosys──► gates ──OpenROAD──► placed + buffered + clock tree
    ──OpenSTA──► SDF (delay of every gate and wire) + capacitance of every net
    ──Icarus───► VCD: every toggle with its exact time, glitches included
    ──gls_power.py──► traces/<run>.npz
```

## What you need

| Tool | Used for |
|---|---|
| `yosys` | synthesis |
| `openroad` | placement, buffering, clock tree (step `pnr`) |
| `sta` (OpenSTA) | SDF + capacitances |
| `iverilog` / `vvp` | simulation (needs `-gspecify` support: any recent version) |
| `python3` + `numpy` | trace building |
| `git` | `make pdk` (downloads FreePDK45) |

Tool names can be changed: `make ... YOSYS=/path/yosys STA=/path/sta OPENROAD=/path/openroad`.

## Run it

All commands from this folder (`security_analyses/gls_sdf`).

```bash
# once
make pdk                      # FreePDK45 (mflowgen) into pdk/freepdk-45nm
make selftest                 # does YOUR Icarus apply SDF delays correctly?

# once per design build
make all BUILD=both           # synth -> pnr -> sta -> sdf -> calib -> check
                              # must end with "CHECK PASS"

# EVERYTHING: traces + analyses, three runs, null test first
make glitch_all BUILD=both JOBS=8

# or the two halves separately:
make glitch_traces BUILD=both JOBS=8      # traces only
#   1. MODE=null ACTS=random  -> glitch_traces/glitch_complete_accelerator_both_random_null.npz
#   2. MODE=tvla ACTS=random  -> glitch_traces/glitch_complete_accelerator_both_random.npz
#   3. MODE=tvla ACTS=fixed   -> glitch_traces/glitch_complete_accelerator_both_fixed.npz
#   (if a run fails, the next ones are not started)

make glitch_analyses BUILD=both          # analyses only
```

Results of a run go to `glitch_outputs/<run>/`:

```
glitch_outputs/glitch_complete_accelerator_both_random/
├── 1st_order_tvla/   ..._1st-order__t-statistic.png  + summary csv
├── 2nd_order_tvla/   ..._2nd-order__t-statistic.png        (univariate)
│                     ..._2nd-order__bivariate__t-heatmap.png, ...max-t-per-cycle.png
│                     + summary csv
├── adla/             ..._adla__statistic.png  + summary csv
└── cycle_log/        ...__cycle_log.csv     one row per cycle: mean energy (fixed/random)
                                             of P_reg, P_comb, P_tot, P_func, P_glitch,
                                             glitch share, 1st/2nd-order t of each,
                                             bivariate max |t| + partner cycle
                      ...__cycle_blocks.csv  one row per (cycle, block): mean energy,
                                             1st/2nd-order t (block = top-level unit,
                                             or one PE / shadow PE in the array)
                      ...__leak_report.txt   every cycle with |t| > 4.5, which test,
                                             which blocks, and whether it comes from
                                             glitches (P_tot leaks, P_func does not)
```
Same plots as `acc_build` / `acc_biv` keep in `../protected/out/`.

Other trace counts: `make glitch_traces BUILD=both JOBS=8 GLITCH_NTRACES=10000`.
One single run: `make traces BUILD=both ACTS=fixed MODE=tvla NTRACES=40000 JOBS=8`.
Trace runs refuse to start until `make check` has passed for that build.

`BUILD` is one of `unprotected`, `arr`, `rq`, `both` — the same four builds as
`../protected/Makefile`. Do `make all` once for each build you need.

## What each step does

| Step | Command | What happens | Output (in `build/<BUILD>/`) |
|---|---|---|---|
| 1 | `make synth` | Yosys turns the RTL into FreePDK45 gates. Top-level blocks (array, accumulator, requantizer, buffers, …) stay separate modules, so every net can be traced back to its block | `netlist_synth.v`, `yosys.log` |
| 2 | `make pnr` | OpenROAD places the gates, adds buffers on high-fanout nets, resizes gates, builds the clock tree, repairs setup/hold. **Needed**: the raw Yosys netlist has single gates driving 2000+ inputs and paths of 40–140 ns on a 10 ns clock | `netlist_pnr.v`, `pnr.spef`, `pnr_timing.rpt` |
| 3 | `make sta` | OpenSTA checks timing, writes the SDF (`-include_typ`, which Icarus needs) and the capacitance of every net | `delays.sdf`, `caps.txt`, `sta_timing.rpt` |
| 4 | `make sdf` | `sdf_for_icarus.py` fixes the SDF for Icarus (Icarus silently ignores conditional `COND` delays and wire `INTERCONNECT` delays: they are merged into plain gate delays) and gives every standard cell a plain instance name in both the SDF and a simulation copy of the netlist (Icarus cannot match names containing `.`; net names are unchanged). `gen_dump.py` lists the netlist scopes to dump | `delays_icarus.sdf`, `netlist_sim.v`, `dump_scopes.vh` |
| 5 | `make calib` | Runs the bench on the **RTL** once to find the capture-window length (same rule as the RTL TVLA bench; internal signals it needs do not exist in a netlist) | `capture.txt` |
| 6 | `make check` | Runs `CHECK_N` traces three ways with the same stimulus: RTL, gate level without delays, gate level with SDF. Checks: every SDF entry applied (no `SDF WARNING`); outputs identical; the "needed" switching energy identical with and without delays (delays may change *when* nets switch, never *what* they end up at); glitch energy 0 without delays and > 0 with them | `check/`, prints `CHECK PASS` |
| 7 | `make traces` / `make glitch_traces` | Splits the traces over `JOBS` parallel simulations. Each simulation writes its VCD into a named pipe and `gls_power.py` reads it at the same time, so no VCD is ever stored. Then the jobs are merged | `glitch_traces/<run>.npz` |

`<run>` = `glitch_complete_accelerator_<BUILD>_<ACTS>` (+ `_null` for `MODE=null`).
`glitch_traces/` also keeps, per job, the simulation log, the trace-building log and the
testbench's `.meta.csv`.

## What is in the `.npz`

Energies in fJ, one row per trace, one column per clock cycle of the capture window.

| Key | Meaning |
|---|---|
| `P_reg` | energy on flip-flop outputs |
| `P_comb` | energy on combinational nets, **glitches included** |
| `P_tot` | `P_reg + P_comb` — these three are what the analysis scripts use |
| `P_func` | energy of the "needed" toggles only (what a glitch-free simulation sees) |
| `P_glitch` | `P_tot - P_func`: the extra energy caused by glitches |
| `P_switch` | switching part only (`½ C VDD²` of every toggle) |
| `P_internal` | `P_tot - P_switch`: cell internal + hidden + flip-flop clock-pin energy |
| `T_tot`, `T_func` | number of toggles (all / needed) |
| `P_block`, `block_names` | energy per block per cycle (`traces × blocks × cycles`); block = top-level unit, or one PE / shadow PE inside the array |
| `E_fine` | energy in sub-cycle bins (`BIN_PS`, default 500 ps → 20 bins per 10 ns cycle): `traces × cycles × bins` |
| `power_model` | `"gate-level FreePDK45, SDF delays: glitches included"` |
| `labels`, `capture_cycles`, `clk_period_ns`, `dut`, `mode`, ... | as in the RTL `.npz` |

How a toggle becomes energy (all from the FreePDK45 library tables, fJ):
* switching energy `½ · C · VDD²` (C = wire + input pins of the net, VDD = 1.1 V)
* + internal energy of the cell driving the net (short-circuit current and internal
  nodes), at its real input transition times and load — different for rising / falling
* + hidden energy of the cell inputs the net feeds
* + every flip-flop's clock-pin energy at each clock edge, which depends on its state (D, Q)

`P_switch` keeps the switching part alone, `P_internal` the rest. A cycle runs from one rising clock edge to
the next. Registers vs combinational is decided by the cell driving the net
(flip-flop or not). The clock net and clock-tree buffers are left out (data-independent).

## Knobs

| Knob | Default | Meaning |
|---|---|---|
| `BUILD` | `both` | `unprotected`, `arr`, `rq`, `both` |
| `ACTS` | `random` | `random` = marginal model, `fixed` = attacker knows the inputs |
| `MODE` | `tvla` | `tvla` = fixed vs random, `null` = fixed vs fixed |
| `GLITCH_NTRACES` | 40000 | traces per run of `make glitch_traces` |
| `NTRACES` | 2000 | traces of a single `make traces` run (split over the jobs; each job gets an even number) |
| `JOBS` | 4 | parallel simulations — set to your number of free cores |
| `SEED` | 1 | as in the RTL flow |
| `SCOPE` | `rtl` | `rtl` = the same blocks the RTL bench dumps (incl. its extra output blocks when `ACTS=fixed`); `all` = the whole chip |
| `BIN_PS` | 500 | `E_fine` bin width in ps; 0 = don't store `E_fine` (40000 traces at 500 ps ≈ 0.5 GB per file; at 100 ps ≈ 2.7 GB) |
| `CLK_NS` | 10 | clock period. Keep 10 (100 MHz) |
| `PNR` | 1 | 1 = use the OpenROAD netlist. 0 = raw Yosys netlist: **not valid for results**, only to test the plumbing without OpenROAD |
| `PERM` | 500 | ADLA permutations |
| `BIV_PERM` | 100 | bivariate: label shuffles for the null of max\|t\| |
| `BIV_MAXLAG` | (empty) | bivariate: largest cycle distance tested; empty = every pair |
| `KEEP_VCD` | 0 | 1 = write the VCD to disk and keep it (≈ 5 MB per trace!) |
| `CHECK_N` | 2 | traces used by `make check` |
| `CORE_UTIL` | 50 | OpenROAD floorplan utilisation (%) |
| `PDK_DIR` | `pdk/freepdk-45nm` | where FreePDK45 is |

## Time and disk

Measured with Icarus 12 on one core, fully masked 5×5 accelerator (`BUILD=both`):

* synthesis ≈ 1 min, OpenSTA ≈ 1 min, `make check` ≈ 5 min
* **simulation ≈ 35–40 s per trace** (gate-level simulation of ~60 000 cells is slow).
* One run of 40 000 traces ≈ 400 core-hours. `make glitch_traces` (3 runs) ≈ 1 200
  core-hours:

  | `JOBS` | one run | all three runs |
  |---|---|---|
  | 8 | ≈ 2 days | ≈ 6–7 days |
  | 16 | ≈ 1 day | ≈ 3 days |
  | 32 | ≈ 13 h | ≈ 1.6 days |

  Set `JOBS` to the number of free cores. Each job keeps its results in memory and
  writes them at its end, so a job that is killed loses its traces — run it where it
  can finish (e.g. in `tmux`/`screen`, or with `nohup`).
* Disk: no VCD is stored (named pipe). Each `.npz` is ≈ 0.5 GB at `BIN_PS=500`.

The analyses add minutes to an hour per run (the bivariate test with 100 shuffles is
the slowest part) — small next to the simulation.

Try `make glitch_all BUILD=both JOBS=8 GLITCH_NTRACES=2000` first, look at the null
test, then start the 40 000 run.

## Parallel jobs — what they do

All jobs use the **same** fixed weights / fixed activations (drawn from `SEED` first).
Job `j > 0` then re-seeds the trace generator (own random group order, own random
traces) and waits `97·j` extra idle cycles after reset, so the free-running on-chip mask
generators are in a different state in every job. Job 0 is cycle-for-cycle the RTL bench.

The requantizer's random-number banks only advance while the requantizer works, so the
idle offset does not shift them. In `BUILD=rq` with `ACTS=fixed`, two jobs can therefore
replay the same requantizer masks on the same fixed data. `merge_npz.py` detects that
(bit-identical fixed traces across jobs) and warns; if you see the warning, use `JOBS=1`
for that run.

## If something goes wrong

* **`make selftest` does not show `z=1 at 5.050 ns` / `z=0 at 5.300 ns`**: your Icarus
  does not apply SDF delays the way this flow expects — stop here.
* **`[sta] WARNING: timing NOT met`**: the simulation is not valid at that clock. Check
  `build/<BUILD>/pnr_timing.rpt`; try a lower `CORE_UTIL`, or look at the worst path in
  `sta_timing.rpt`.
* **`make check` says outputs differ / P_func differs**: a timing problem or a broken SDF
  annotation. Do not run traces.
* **OpenROAD fails**: FreePDK45 uses the same NanGate cells as the `nangate45` platform of
  OpenROAD-flow-scripts — copy the failing setting from there into `pnr/pnr.tcl`.
* **Yosys "removing const-x"**: known Yosys issue (same check as in `timing/`); re-run.

## Files

```
glitch_traces/               (created) the traces, one .npz per run
glitch_outputs/              (created) plots of make glitch_analyses
Makefile                     all steps
synth/synth.tcl              Yosys
pnr/pnr.tcl, pnr/gls.sdc     OpenROAD
sta/sta.tcl                  OpenSTA: timing, SDF, capacitances
scripts/export_caps.tcl      net capacitance + driving cell, for every net
scripts/sdf_for_icarus.py    makes the SDF usable by Icarus
scripts/gen_dump.py          dump list (never enters a standard cell)
scripts/gls_power.py         VCD -> glitch-aware traces (.npz)
scripts/liberty_power.py     reads the library's internal-power tables
scripts/merge_npz.py         joins the parallel jobs
scripts/check_gls.py         verdict of make check
scripts/cycle_report.py      cycle-by-cycle + per-block leak log
tb/tb_tvla_accelerator_gls.sv  the RTL TVLA bench + the few changes a netlist needs
tb/timescale.v               `timescale for the cell library (it has none)
selftest/                    1-minute Icarus SDF check
```
