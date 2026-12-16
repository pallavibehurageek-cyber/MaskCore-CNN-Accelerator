#!/usr/bin/env python3
"""
check_gls.py -- the 'make check' verdict. Reads build/<BUILD>/check/:
  rtl.outputs.csv / zd.outputs.csv / sdf.outputs.csv   accelerator outputs
  zd.npz / sdf.npz                                     power traces
PASS needs:
  1. gate-level outputs == RTL outputs (zero delay AND with SDF)
  2. functional energy P_func: SDF run == zero-delay run
     (delays may only change WHEN nets switch, never WHAT they end up at;
      a mismatch = timing violation or a broken SDF annotation)
  3. zero-delay run has no glitch energy, SDF run has some
  4. every SDF entry was applied (no "SDF WARNING" in the SDF run's log)
"""
import os
import sys

import numpy as np


def main(d):
    ok = True
    w = [l for l in open(os.path.join(d, "sdf.log")) if "SDF WARNING" in l or "SDF ERROR" in l]
    print("  SDF annotation            : %s" % ("all applied" if not w else
          "%d entries NOT applied, e.g. %s" % (len(w), w[0].strip())))
    ok &= not w
    rtl = open(os.path.join(d, "rtl.outputs.csv")).read()
    for m in ("zd", "sdf"):
        same = open(os.path.join(d, m + ".outputs.csv")).read() == rtl
        print("  outputs %-3s == RTL : %s" % (m, "yes" if same else "NO"))
        ok &= same
    zd = np.load(os.path.join(d, "zd.npz"))
    sd = np.load(os.path.join(d, "sdf.npz"))
    rel = np.abs(zd["P_func"] - sd["P_func"]).sum() / max(1e-12, zd["P_func"].sum())
    print("  P_func  SDF vs zero delay : relative difference %.2e %s" % (rel, "" if rel < 1e-6 else "(should be 0)"))
    ok &= rel < 1e-6
    gz = abs(zd["P_glitch"].sum()) / max(1e-12, zd["P_tot"].sum())
    gs = sd["P_glitch"].sum() / max(1e-12, sd["P_tot"].sum())
    print("  glitch energy share       : zero delay %.2f %%, SDF %.2f %%" % (100 * gz, 100 * gs))
    tz, ts = int(zd["T_tot"].sum()), int(sd["T_tot"].sum())
    print("  toggles in the windows    : zero delay %d, SDF %d (+%.1f %%)" % (tz, ts, 100.0 * (ts - tz) / max(1, tz)))
    ok &= gz < 1e-9 and gs > 0
    print("CHECK %s" % ("PASS" if ok else "FAIL"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(sys.argv[1])
