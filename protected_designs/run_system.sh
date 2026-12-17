#!/bin/bash
# Runs the full-accelerator workload twice (original vs shuffled requantizer) and diffs the logs.
#   sim/run_system.sh <flexnn_top|top_masked_act> [ROWS COLS WAVES POOL NRUN BTB SEED]
# Env: ORIG_SRC=<dir with the original source_1 *.sv>  MASKED_SRC=<dir with the masked-array sources>
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ORIG_SRC=${ORIG_SRC:?set ORIG_SRC to the original source_1/source directory}
TOP=${1:-flexnn_top}; ROWS=${2:-4}; COLS=${3:-4}; WAVES=${4:-4}; POOL=${5:-1}; NRUN=${6:-60}; BTB=${7:-0}; SEED=${8:-1}
B=$ROOT/build/sys_${TOP}_${ROWS}x${COLS}_w${WAVES}_p${POOL}_b${BTB}_s${SEED}; mkdir -p $B
EXTRA=""; MASKCONN=""
if [ "$TOP" = top_masked_act ]; then
  MS=${MASKED_SRC:?set MASKED_SRC to protected_designs/source}
  EXTRA="$MS/top_masked_act.sv $MS/systolic_array_masked_act.sv $MS/processing_element_masked_act.sv $MS/act_masker.sv $MS/masked_act_multiplier.sv $B/share_multiplier.sv"
  MASKCONN=".mask_en(1'b1),"
  # masked_wt_multiplier.sv also redeclares half_adder/full_adder; take only share_multiplier from it
  awk '/^module share_multiplier/{p=1} p{print} p&&/^endmodule/{exit}' $MS/masked_wt_multiplier.sv > $B/share_multiplier.sv
  OSRC=$(ls $ORIG_SRC/*.sv | grep -v -E '/top\.sv$')      # flexnn_top not needed
else
  OSRC=$(ls $ORIG_SRC/*.sv)
fi
DEFS="-DTOPMOD=$TOP -DROWS=$ROWS -DCOLS=$COLS -DWAVES=$WAVES -DPOOL=$POOL -DNRUN=$NRUN -DBTB=$BTB"
# --- build 1: original requantizer
iverilog -g2012 $DEFS "-DMASKCONN=$MASKCONN" "-DPFX=\"$B/orig\"" -o $B/orig.vvp $ROOT/sim/tb_system_equiv.sv $OSRC $EXTRA
# --- build 2: shuffled requantizer (requantization_block.sv replaced; two files added)
NSRC=$(echo "$OSRC" | grep -v requantization_block.sv)
iverilog -g2012 -DSHUF_BUILD $DEFS "-DMASKCONN=$MASKCONN" "-DPFX=\"$B/new\"" -o $B/new.vvp $ROOT/sim/tb_system_equiv.sv $NSRC \
    $ROOT/source/requantization_block.sv $ROOT/source/requantize_shuffled.sv $ROOT/source/requantize.sv $EXTRA
vvp $B/orig.vvp +SEED=$SEED | grep -v '^\$finish'
vvp $B/new.vvp  +SEED=$SEED | grep -v '^\$finish'
# Latency differs, so lines of different columns interleave differently in time. Compare what matters:
# for every (record type, column) the ORDERED sequence of values (stable sort keeps in-column order).
norm() { grep -v '^RUN' "$1" | sort -s -k1,1 -k2,2; }
norm $B/orig_data.txt > $B/orig_data.norm; norm $B/new_data.txt > $B/new_data.norm
if cmp -s $B/orig_data.norm $B/new_data.norm; then
  echo "  DATA  : IDENTICAL per column ($(wc -l < $B/new_data.norm) records: requantizer outputs Q, scratchpad writes W, readback R)"
else
  echo "  DATA  : MISMATCH"; diff $B/orig_data.norm $B/new_data.norm | head -10; exit 1
fi
if [ "$BTB" = 0 ]; then
  O=$(sed -n 's/.*array_compute_done=\([0-9]*\) done=\([0-9]*\)/\1 \2/p' $B/orig_timing.txt | sort | uniq -c | sort -rn | head -3 | awk '{printf "[acd=%s done=%s x%s] ",$2,$3,$1}')
  W=$(sed -n 's/.*array_compute_done=\([0-9]*\) done=\([0-9]*\)/\1 \2/p' $B/new_timing.txt  | sort | uniq -c | sort -rn | head -3 | awk '{printf "[acd=%s done=%s x%s] ",$2,$3,$1}')
  echo "  TIMING: start->array_compute_done / start->done  orig: $O"
  echo "                                                  new : $W"
fi
