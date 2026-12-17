# Masked-array QIF evaluation

This experiment measures quantitative information flow (QIF) from the **centre PE** of the current `systolic_array_wmask_shared` implementation. It complements the existing TVLA, second-order TVLA, ADLA, and gate-level glitch-aware flows.

The testbench is intentionally tied to the current RTL rather than the older two-share masked-array implementation from the historical `countermeasures_utkarsh` branch.

## What is measured

- **Secret:** the signed INT8 weight stored by the centre PE (row 2, column 2).
- **Context:** the other weights and the activation tile, freshly randomized for each trace and marginalized by the estimator.
- **Capture scope:** only `dut.g_row[2].g_col[2].pe_inst` is dumped.
- **Masking:** the DUT refreshes its row masks before every weight load. Mask refresh and weight loading are outside the capture window.
- **Positive control:** `MASK_EN=0` sets the row masks to zero, so the centre PE receives an unmasked weight share.

The testbench sweeps all 256 signed INT8 secret values exactly once per 256-trace block, in a freshly shuffled order. This keeps the classes balanced without using a monotonically increasing secret sequence. It also self-checks that exactly one valid operation reaches the centre PE in each capture window and that the observed activation matches the injected activation.

## Build

Run from the repository root:

```bash
mkdir -p security_analyses/protected/build
mkdir -p security_analyses/protected/traces
mkdir -p security_analyses/protected/out

iverilog -g2012 \
  -I security_analyses/unprotected \
  -s tb_qif_array_centre_wmask_shared \
  -o security_analyses/protected/build/tb_qif_array_centre_wmask_shared.vvp \
  source/multiplier.sv \
  protected_designs/source/systolic_array_wmask_shared.sv \
  security_analyses/protected/tb/tb_qif_array_centre_wmask_shared.sv
```

## Functional check first

Before collecting QIF traces, run the existing functional-equivalence test for the same shared-mask array:

\`\`\`bash
cd security_analyses/protected
make func DUT=wmask_shared_array
\`\`\`

Return to the repository root before following the capture commands below.

## Run the masked capture and positive control

Start with a smaller pilot to check that the simulation and analysis pipeline complete:

```bash
vvp security_analyses/protected/build/tb_qif_array_centre_wmask_shared.vvp \
  +SEED=1 +MASK_EN=1 +QN=65536 \
  +TAG=qif_centre_wmask +OUTDIR=security_analyses/protected/traces
```

Run the unmasked positive control with the same stimulus seed and trace count:

```bash
vvp security_analyses/protected/build/tb_qif_array_centre_wmask_shared.vvp \
  +SEED=1 +MASK_EN=0 +QN=65536 \
  +TAG=qif_centre_wmask_off +OUTDIR=security_analyses/protected/traces
```

For a more stable estimate with `--bins 32`, use `+QN=819200`: this gives 3,200 traces per secret value, or 100 traces per secret per equal-frequency bin. `QN` must be at least 256 and divisible by 256. The larger run is substantially more expensive.

## Convert the traces

Run the existing estimator validation first:

```bash
(cd security_analyses/unprotected/scripts && python3 qif_validate.py)
```

Convert both VCD captures with their metadata sidecars:

```bash
python3 security_analyses/unprotected/scripts/vcd_power.py \
  --vcd security_analyses/protected/traces/qif_centre_wmask.vcd \
  --meta security_analyses/protected/traces/qif_centre_wmask.meta.csv \
  --out security_analyses/protected/traces/qif_centre_wmask.npz

python3 security_analyses/unprotected/scripts/vcd_power.py \
  --vcd security_analyses/protected/traces/qif_centre_wmask_off.vcd \
  --meta security_analyses/protected/traces/qif_centre_wmask_off.meta.csv \
  --out security_analyses/protected/traces/qif_centre_wmask_off.npz
```

## Estimate QIF

```bash
python3 security_analyses/unprotected/scripts/run_qif_centre.py \
  --npz security_analyses/protected/traces/qif_centre_wmask.npz \
  --bins 32 --secret-name Weight \
  --plot security_analyses/protected/out/qif_centre_wmask \
  --csv security_analyses/protected/out/qif_centre_wmask_summary.csv

python3 security_analyses/unprotected/scripts/run_qif_centre.py \
  --npz security_analyses/protected/traces/qif_centre_wmask_off.npz \
  --bins 32 --secret-name Weight \
  --plot security_analyses/protected/out/qif_centre_wmask_off \
  --csv security_analyses/protected/out/qif_centre_wmask_summary.csv
```

Compare the per-cycle mutual-information curves and null-test bias floors for the masked run and positive control. Do not report a low estimate as proof of security; include the trace count, bin count, null-test result, and estimator validation status.

## Scope and limitations

This is a **zero-delay RTL-level, centre-PE-local** QIF experiment. It does not measure the entire accelerator, the shadow-column recombination path, routing/capacitance weighting, or glitch leakage. The existing gate-level SDF analysis remains necessary for timing-dependent glitches, and full-chip security claims require a clearly stated physical attack model and validated implementation-level measurements.
