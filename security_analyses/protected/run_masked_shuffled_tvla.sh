#!/usr/bin/env bash
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
NTRACES=${1:-10000}
SEED=${2:-1}
if [[ -z "${PYTHON:-}" ]]; then
    if command -v python3 >/dev/null 2>&1; then
        PYTHON=python3
    elif command -v python >/dev/null 2>&1; then
        PYTHON=python
    else
        echo "error: Python not found; install Python or set PYTHON to its executable" >&2
        exit 127
    fi
fi
TAG="masked_act_shuffled_${NTRACES}_seed${SEED}"
BUILD="$HERE/build"
TRACES="$HERE/traces"
NPZ="$TRACES/$TAG.npz"
VCD="$TRACES/$TAG.vcd"
META="$TRACES/$TAG.meta.csv"
TVLA_OUT="$HERE/out/tvla_outputs/masked_act_shuffled"
TVLA2_OUT="$HERE/out/second_order_tvla_outputs/masked_act_shuffled"

mkdir -p "$BUILD" "$TRACES" "$TVLA_OUT" "$TVLA2_OUT"

iverilog -g2012 -I "$ROOT/security_analyses/unprotected" \
    -o "$BUILD/tb_tvla_masked_top_shuffled.vvp" \
    "$HERE/tb/tb_tvla_masked_top_shuffled.sv" \
    "$ROOT/source/address_generator.sv" \
    "$ROOT/source/activation_unit.sv" \
    "$ROOT/source/global_buffer.sv" \
    "$ROOT/source/load_controller.sv" \
    "$ROOT/source/maxpool_unit.sv" \
    "$ROOT/source/partial_sum_accumulators.sv" \
    "$ROOT/source/scratchpad.sv" \
    "$ROOT/source/sram_2p.sv" \
    "$ROOT/protected_designs/source/act_masker.sv" \
    "$ROOT/protected_designs/source/masked_act_multiplier.sv" \
    "$ROOT/protected_designs/source/masked_wt_multiplier.sv" \
    "$ROOT/protected_designs/source/processing_element_masked_act.sv" \
    "$ROOT/protected_designs/source/systolic_array_masked_act.sv" \
    "$ROOT/protected_designs/source/top_masked_act.sv" \
    "$ROOT/protected_designs/requantization_block.sv" \
    "$ROOT/protected_designs/requantize_shuffled.sv" \
    "$ROOT/protected_designs/requantize.sv"

vvp -n "$BUILD/tb_tvla_masked_top_shuffled.vvp" \
    "+NTRACES=$NTRACES" "+SEED=$SEED" +MODE=tvla +TVLA_TARGET=act \
    +DUMP_FMT=vcd "+TAG=$TAG" "+OUTDIR=$TRACES"

"$PYTHON" "$ROOT/security_analyses/unprotected/scripts/vcd_power.py" \
    --vcd "$VCD" --meta "$META" --out "$NPZ" \
    --reg-regex '^tb_tvla_masked_top_shuffled\.trace_state_'
"$PYTHON" "$ROOT/security_analyses/unprotected/scripts/run_tvla.py" \
    --npz "$NPZ" --profile --plot "$TVLA_OUT/$TAG"
"$PYTHON" "$HERE/scripts/run_tvla_second_order.py" \
    --npz "$NPZ" --compare --plot "$TVLA2_OUT/$TAG"
