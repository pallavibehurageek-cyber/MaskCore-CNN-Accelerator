#!/usr/bin/env bash
# Checks that YOUR Icarus applies SDF delays correctly.
# Usage: selftest/run.sh <path to freepdk-45nm/stdcells.v>
set -e
CELLS=${1:?give the path to stdcells.v}
cd "$(dirname "$0")"
python3 ../scripts/sdf_for_icarus.py xor_glitch.sdf xor_glitch_icarus.sdf
for s in xor_glitch.sdf xor_glitch_icarus.sdf; do
  iverilog -g2012 -gspecify -DSDF=\"$s\" -o st.vvp tb_xor_glitch.v xor_glitch.v "$CELLS" 2>/dev/null
  out=$(vvp st.vvp | grep "z=")
  echo "== $s"; echo "$out"
done
echo
echo "PASS if the *_icarus.sdf run shows:  z=1 at 5.050 ns  and  z=0 at 5.300 ns"
echo "(the raw OpenSTA-style file shows other times: Icarus skips its COND and wire delays)"
