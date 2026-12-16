# MaskCore — Side-Channel-Aware CNN Accelerator

MaskCore is an RTL-based convolutional neural network (CNN) accelerator project exploring arithmetic masking as a hardware countermeasure against side-channel leakage. The repository contains baseline and protected RTL, simulation testbenches, security-analysis flows, physical-design/timing collateral, and area reports.

The work studies the trade-offs between protection coverage, functional correctness, implementation cost, timing, and simulated leakage. Masking is not treated as a blanket guarantee of security: the included analyses are evidence about the evaluated designs and models, not proof of resistance to every physical attack.

## Project scope

The accelerator is organized around a systolic-array datapath and supporting control and memory components. The explored protection mechanisms include masking of weights and activations, partial-sum accumulation, and requantization, together with mask generation, sharing, buffering, and recombination.

The repository includes both unprotected reference designs and multiple protected design variants. They support comparisons of functionality, area, timing, and side-channel behaviour.

## Repository layout

| Path | Contents |
|---|---|
| `source/` | Baseline SystemVerilog RTL for the accelerator datapath, including the processing element, systolic array, multiplier, accumulator, requantization, buffers, and top-level design. |
| `protected_designs/source/` | RTL for protected datapath and masking variants. |
| `protected_designs/complete_accelerator/` | Integrated protected-accelerator implementation and supporting RTL. |
| `protected_designs/sim/` | Simulation collateral for protected-design checks. |
| `sim/` | Module-level testbenches for the baseline datapath. |
| `security_analyses/unprotected/` | Side-channel analysis collateral for unprotected designs. |
| `security_analyses/protected/` | Side-channel analysis collateral for protected designs, including scripts and testbenches. |
| `security_analyses/gls_sdf/` | Gate-level, SDF-aware trace generation and glitch-aware leakage analysis. See its [README](security_analyses/gls_sdf/README.md). |
| `area_overhead_analysis/` | Area reports, synthesis/implementation scripts, constraints, and supporting result files. |
| `timing/` | Timing constraints, implementation scripts, derived PDK files, and routed timing results. |
| `45_nm_PDK/cadence/` | 45 nm Cadence GPDK045 collateral, including LEF, Liberty, QRC technology, capacitance-table, and Genus/Innovus script files. |
| `temp_analysis_files.zip` | Archived temporary analysis files. |

## Verification and evaluation

### Functional simulation

The repository includes SystemVerilog testbenches for key datapath blocks and the top-level accelerator. Protected and unprotected implementations are available for comparative functional checks. Consult the relevant Makefiles and testbench sources in `sim/`, `protected_designs/`, and `security_analyses/` for design-specific targets and parameters.

### Side-channel analysis

The security-analysis area contains unprotected and protected analysis environments. The gate-level SDF flow models timing-dependent switching and glitches rather than relying only on zero-delay RTL activity.

For the documented gate-level trace-and-analysis flow:

```bash
cd security_analyses/gls_sdf
make glitch_all BUILD=both JOBS=8
```

This flow relies on the prerequisites and setup described in [security_analyses/gls_sdf/README.md](security_analyses/gls_sdf/README.md). Its results are simulation-based leakage measurements; they should not be interpreted as a certification of physical side-channel resistance.

### Timing and physical implementation

The complete-accelerator timing report records a 5×5 design evaluated at 100 MHz using the 45 nm GPDK045 libraries. It documents post-route setup and hold checks at fast and slow corners, along with the implementation flow and reported routing results.

To rerun the documented timing implementation from the repository root:

```bash
timing/scripts/run_design.sh acc_both_masked_nrq1
```

PDK path configuration is handled by `timing/scripts/pdk_gpdk045.sh`. Review [timing/REPORT_v2.md](timing/REPORT_v2.md) before interpreting the stored results: the report identifies the RTL snapshot used for that run and notes that timing should be rerun after RTL changes.

### Area analysis

The area-analysis directory contains post-route area comparisons for individual blocks and complete accelerator variants, plus a block-level breakdown for the integrated protected design.

- [Area overhead report](area_overhead_analysis/REPORT.md)
- [Per-block area report](area_overhead_analysis/BLOCK_AREA_REPORT.md)

The reports define their measurement conditions and distinguish block-level results from the timing-closed complete-accelerator builds. Use those conditions when comparing numbers.

## Main tools and formats

The repository uses or contains collateral for:

- Verilog and SystemVerilog RTL
- Icarus Verilog (`iverilog` / `vvp`) for simulation
- Yosys for synthesis
- OpenROAD for physical implementation
- OpenSTA (`sta`) for timing analysis
- Python 3 and NumPy for analysis and trace processing
- GNU Make for documented automation flows
- Cadence Genus/Innovus-oriented scripts and GPDK045 technology files

Exact tool versions, libraries, environment variables, and build options are flow-specific; consult the scripts and reports before running a flow.

## Limitations and interpretation

- Arithmetic masking introduces area, register, routing, and timing costs that depend on the chosen architecture and implementation.
- Mask-generation quality, mask reuse, datapath coverage, and unprotected logic affect the protection actually provided.
- TVLA, second-order analysis, ADLA, and glitch-aware simulation are analysis techniques, not proof against all attack models.
- Reported PPA and timing results apply to the RTL, constraints, libraries, and tool settings recorded by each report. Re-run the flows after changing RTL, parameters, constraints, or technology files.

## Project status

The repository is maintained as an ongoing design and evaluation project. RTL, verification collateral, security analyses, and implementation results may evolve; use the accompanying reports and scripts as the source of truth for each recorded experiment.
