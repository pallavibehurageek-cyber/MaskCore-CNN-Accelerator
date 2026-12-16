#!/usr/bin/env python3
"""
merge_npz.py -- join the per-job trace files of one run into one .npz.

Every job of a run used the same fixed weights/activations and its own
random traces (see +JOB in the testbench), so the traces simply stack.
Also warns if two jobs produced bit-identical FIXED-group traces (that would
mean they replayed the same on-chip masks; see the README).

Usage: merge_npz.py out.npz job0.npz job1.npz ...
"""
import sys

import numpy as np

PER_TRACE = ("P_reg", "P_comb", "P_tot", "P_func", "P_glitch", "T_tot", "T_func",
             "E_fine", "P_block", "P_switch", "P_internal", "labels", "secret_id", "secret_val", "context_id", "context_val")


def main(out, files):
    ds = [np.load(f, allow_pickle=False) for f in files]
    keys = ds[0].files
    for f, d in zip(files, ds):
        if int(d["capture_cycles"]) != int(ds[0]["capture_cycles"]):
            sys.exit("merge_npz: %s has a different capture length" % f)
        if "block_names" in keys and list(d["block_names"]) != list(ds[0]["block_names"]):
            sys.exit("merge_npz: %s has different blocks" % f)
    res = {}
    for k in keys:
        if k in PER_TRACE:
            res[k] = np.concatenate([d[k] for d in ds], axis=0)
        else:
            res[k] = ds[0][k]
    # cross-job duplicate check (fixed group). A design with no on-chip
    # randomness (unprotected, ACTS=fixed) repeats its fixed traces anyway;
    # only warn when the traces WITHIN a job are distinct but repeat ACROSS jobs.
    seen, cross, within, nfix = {}, 0, 0, 0
    for j, d in enumerate(ds):
        P, lab = d["P_tot"], d["labels"]
        local = set()
        for i in np.nonzero(lab == 0)[0]:
            h = P[i].tobytes()
            nfix += 1
            if h in local:
                within += 1
            local.add(h)
            if h in seen and seen[h] != j:
                cross += 1
            seen.setdefault(h, j)
    if cross and within < 0.5 * nfix:
        print("[merge] WARNING: %d fixed-group traces are exact copies of a trace from another "
              "job (same on-chip masks replayed). Use JOBS=1 for this build/ACTS, see README." % cross)
    np.savez_compressed(out, **res)
    lab = res["labels"]
    print("[merge] %d jobs -> %s : %d traces (fixed %d, random %d)"
          % (len(files), out, len(lab), int((lab == 0).sum()), int((lab == 1).sum())))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
