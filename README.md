# MaskCore — Side-Channel-Aware CNN Accelerator

MaskCore is an RTL-based convolutional neural network (CNN) accelerator project that explores arithmetic masking as a hardware countermeasure against side-channel leakage. The repository brings together baseline and protected SystemVerilog designs, functional testbenches, side-channel analysis flows, and 45 nm physical-design, area, and timing collateral.

The evaluation focuses on the trade-offs between functional correctness, protection coverage, implementation cost, timing, and simulated leakage. Masking is not treated as a blanket security guarantee: the included measurements apply to the evaluated RTL, models, libraries, constraints, and tool settings.

## Project scope

The accelerator is built around a systolic-array datapath with supporting control, buffering, accumulation, requantization, activation, and pooling logic. The repository contains baseline implementations alongside multiple protected variants.

Protection experiments cover weight masking, activation masking, combinations of the two, shared-mask systolic-array architectures, and masked requantization. The complete-accelerator RTL provides separate configurations for array-only masking, requantizer-only masking, and combined array-plus-requantizer masking.

## Design variants

| Design files | Configuration |
|---|---|
| `protected_designs/complete_accelerator/top.sv` | Unprotected complete-accelerator reference. |
| `protected_designs/complete_accelerator/top_protected_arr_only.sv` | Protected systolic array with the baseline requantization path. |
| `protected_designs/complete_accelerator/top_protected_rq_only.sv` | Baseline systolic array with a protected requantization path. |
| `protected_designs/complete_accelerator/top_protected.sv` | Combined protected array and protected requantization configuration. |

The additional RTL variants in `protected_designs/source/` include masked multipliers, masked processing elements and arrays, activation-link masking, and a shared-weight-mask array. The related testbenches and analysis Makefiles document the supported design selections and parameters.

## Repository layout

| Path | Contents |
|---|---|
| `source/` | Baseline SystemVerilog RTL for the datapath, including the processing element, systolic array, multiplier, accumulator, requantization, buffers, and top-level modules. |
| `sim/` | Module-level testbenches for baseline datapath blocks. |
| `protected_designs/source/` | RTL for protected datapath, multiplier, processing-element, and systolic-array variants. |
| `protected_designs/complete_accelerator/` | Integrated accelerator RTL, unprotected and protected top-level variants, and functional, throughput, latency, and TVLA testbenches. |
| `protected_designs/sim/` | Simulation collateral for protected-design functional checks. |
| `security_analyses/unprotected/` | Side-channel capture infrastructure and analysis scripts for unprotected designs. |
| `security_analyses/protected/` | Side-channel testbenches and analysis flows for protected designs, including first-order TVLA, second-order TVLA, ADLA, and the masked-array QIF experiment. |
| `security_analyses/gls_sdf/` | Gate-level, SDF-aware trace generation and glitch-aware leakage analysis. See the [GLS/SDF guide](security_analyses/gls_sdf/README.md). |
| `area_overhead_analysis/` | Synthesis and physical-implementation scripts, area reports, and supporting results. |
| `timing/` | Timing constraints, implementation scripts, PDK configuration, derived files, and routed timing results. |
| `45_nm_PDK/cadence/` | Cadence GPDK045 collateral, including technology, LEF, Liberty, QRC, and implementation scripts. |
| `protected_designs.zip` | Archive of protected-design collateral. |
| `temp_analysis_files.zip` | Archive of temporary analysis files. |

## Verification and evaluation

### Functional verification

SystemVerilog testbenches cover key datapath blocks, protected-array behaviour, and complete-accelerator operation. The complete-accelerator directory includes functional and throughput testbenches, a requantizer-latency testbench, and an accelerator TVLA testbench.

For design-specific compile and run targets, parameters, and prerequisites, consult the Makefiles in the relevant directories. The protected side-channel Makefile also provides functional checks for selected masked-array configurations.

### Side-channel analysis

The security-analysis collateral includes first-order TVLA, second-order TVLA (including univariate and bivariate analysis where supported), and ADLA. Null tests and masking-off positive controls are included in the protected-design flow to help check the analysis setup.

The gate-level SDF flow in `security_analyses/gls_sdf/` models timing-dependent switching and glitches rather than relying only on zero-delay RTL activity. It uses Yosys, OpenROAD, OpenSTA, and Icarus Verilog to generate gate-level traces, followed by leakage analysis.

To run the documented glitch-aware flow:

```bash
cd security_analyses/gls_sdf
make glitch_all BUILD=both JOBS=8
```

The flow prerequisites, build choices, trace options, output files, and interpretation notes are documented in [security_analyses/gls_sdf/README.md](security_analyses/gls_sdf/README.md). The directory also contains the glitch-sensitivity analysis script and saved sensitivity outputs, including plots, CSV summaries, and logs under `scripts/` and `glitch_outputs/`.

### Quantitative information-flow analysis

The repository also includes an experimental QIF capture for the **centre PE of the current shared-mask systolic array**. It sweeps the full signed INT8 centre-weight secret space, records local PE activity, and supports an unmasked positive control through `MASK_EN=0`.

- Testbench: [`tb_qif_array_centre_wmask_shared.sv`](security_analyses/protected/tb/tb_qif_array_centre_wmask_shared.sv)
- Build, capture, conversion, and estimation instructions: [`QIF_MASKED_ARRAY.md`](security_analyses/protected/QIF_MASKED_ARRAY.md)

The capture reuses the QIF metadata, VCD conversion, and estimation utilities under `security_analyses/unprotected/`. It measures zero-delay RTL activity at one PE, not full-chip leakage, and does not include glitch effects. Interpret the result alongside the gate-level SDF analysis; a low QIF estimate is not proof of security.

These analysis results are simulation-based measurements. They are not certification of resistance to every physical side-channel attack.

### Timing and physical implementation

The complete-accelerator timing report records a 5×5 design evaluated at 100 MHz using the 45 nm GPDK045 libraries. It documents post-route setup and hold checks at fast and slow corners, together with implementation and routing results.

To rerun the documented timing implementation from the repository root:

```bash
timing/scripts/run_design.sh acc_both_masked_nrq1
```

PDK path configuration is handled by `timing/scripts/pdk_gpdk045.sh`. Review [timing/REPORT_v2.md](timing/REPORT_v2.md) before interpreting the stored results: the report identifies the RTL snapshot used for that run and notes that timing should be rerun after RTL or constraint changes.

### Area analysis

The area-analysis directory contains post-route area comparisons for individual blocks and complete accelerator variants, plus a block-level breakdown for the integrated protected design.

- [Area overhead report](area_overhead_analysis/REPORT.md)
- [Per-block area report](area_overhead_analysis/BLOCK_AREA_REPORT.md)

The reports define their measurement conditions and distinguish block-level results from the timing-closed complete-accelerator builds. Use those conditions when comparing reported values.

## Tools and formats

The repository uses or includes collateral for:

- Verilog and SystemVerilog RTL
- Icarus Verilog (`iverilog` / `vvp`) for simulation
- Yosys for synthesis
- OpenROAD for physical implementation
- OpenSTA (`sta`) for timing analysis
- Python 3, NumPy, and analysis/plotting scripts for trace processing
- GNU Make for documented automation flows
- Cadence Genus/Innovus-oriented scripts and GPDK045 technology files

Exact tool versions, libraries, environment variables, and build options are flow-specific. Consult the relevant scripts and reports before running a flow.

## Limitations and interpretation

- Arithmetic masking introduces area, register, routing, and timing costs that depend on the chosen architecture and implementation.
- Mask-generation quality, mask reuse, datapath coverage, and unprotected logic affect the protection actually provided.
- TVLA, second-order analysis, ADLA, QIF, and glitch-aware simulation are analysis techniques, not proof against all attack models.
- The masked-array QIF experiment is centre-PE-local and zero-delay; it does not replace full-array or gate-level leakage evaluation.
- PPA and timing results apply to the RTL, constraints, libraries, and tool settings recorded by each report. Re-run the flows after changing RTL, parameters, constraints, or technology files.
- Stored analysis outputs are tied to their recorded trace configuration and design snapshot; they should not be assumed to describe later RTL revisions automatically.

## Project status

The repository is maintained as an ongoing design and evaluation project. RTL, verification collateral, security analyses, and implementation results may evolve. Use the accompanying Makefiles, reports, and analysis documentation as the source of truth for each recorded experiment.
