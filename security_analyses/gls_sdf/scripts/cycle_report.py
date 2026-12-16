#!/usr/bin/env python3
"""
cycle_report.py -- cycle-by-cycle log of one glitch trace file, to find out
WHERE (which cycle, which block) and HOW (registers, combinational logic,
glitches) a leak happens.

Writes, with prefix OUT:
  OUT__cycle_log.csv    one row per cycle:
      mean energy of the fixed / random group for P_reg, P_comb, P_tot, P_func,
      P_glitch, P_switch (wire charging only), P_internal (cell internal /
      hidden / clock-pin energy); glitch share of the cycle;
      1st-order t and 2nd-order univariate t for every proxy;
      bivariate 2nd-order (P_tot): max |t| over all pairs that contain the
      cycle, and the partner cycle of that maximum
  OUT__cycle_blocks.csv one row per (cycle, block): mean energy fixed / random,
      1st-order t, 2nd-order univariate t (P_block from gls_power.py: one block
      per top-level unit, one per PE / shadow PE inside the array)
  OUT__leak_report.txt  plain-language summary: every cycle with |t| > 4.5 in
      any test, and the blocks with the largest |t| in that cycle

Statistics: Welch t between the two groups (labels 0 = fixed, 1 = random).
2nd-order univariate: values centred on their own group mean, then squared.
Bivariate: centred product of two cycles. These are the textbook definitions;
the official plots come from your run_tvla*.py / run_adla.py scripts.

Usage: cycle_report.py --npz run.npz --out dir/prefix [--null] [--thr 4.5]
"""
import argparse
import os

import numpy as np

PROXIES_ALL = ("P_reg", "P_comb", "P_tot", "P_func", "P_glitch", "P_switch", "P_internal")


def welch(a, b):
    """t per column between row groups a and b (columns = cycles / pairs)."""
    na, nb = a.shape[0], b.shape[0]
    va, vb = a.var(axis=0, ddof=1), b.var(axis=0, ddof=1)
    den = np.sqrt(va / na + vb / nb)
    ma, mb = a.mean(axis=0), b.mean(axis=0)
    ok = den > 1e-9 * (np.abs(ma) + np.abs(mb)) + 1e-30    # zero spread (rounding only) -> t = 0
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (ma - mb) / den
    return np.where(ok, t, 0.0)


def t1(x, lab):
    return welch(x[lab == 0], x[lab == 1])


def t2(x, lab):
    a, b = x[lab == 0], x[lab == 1]
    return welch((a - a.mean(axis=0)) ** 2, (b - b.mean(axis=0)) ** 2)


def bivariate(x, lab, chunk=64):
    """max |t| of the centred product over all pairs (i<j) that contain each
    cycle, and the partner cycle. x: traces x cycles."""
    a, b = x[lab == 0], x[lab == 1]
    a = a - a.mean(axis=0)
    b = b - b.mean(axis=0)
    n = x.shape[1]
    best = np.zeros(n)
    partner = np.full(n, -1)
    active = np.nonzero((x.std(axis=0) > 0))[0]       # constant cycles cannot leak
    for i0 in range(0, len(active), chunk):
        I = active[i0:i0 + chunk]
        for i in I:
            J = active[active > i]
            if len(J) == 0:
                continue
            t = np.abs(welch(a[:, [i]] * a[:, J], b[:, [i]] * b[:, J]))
            k = int(np.argmax(t))
            if t[k] > best[i]:
                best[i], partner[i] = t[k], J[k]
            upd = t > best[J]
            best[J[upd]] = t[upd]
            partner[J[upd]] = i
    return best, partner


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--npz", required=True)
    ap.add_argument("--out", required=True, help="output prefix (dir/name)")
    ap.add_argument("--null", action="store_true", help="fixed-vs-fixed dataset")
    ap.add_argument("--thr", type=float, default=4.5)
    ap.add_argument("--top", type=int, default=5, help="blocks listed per leaking cycle")
    args = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)

    d = np.load(args.npz, allow_pickle=False)
    PROXIES = tuple(p for p in PROXIES_ALL if p in d.files)
    lab = d["labels"].astype(int)
    ncyc = int(d["capture_cycles"])
    nF, nR = int((lab == 0).sum()), int((lab == 1).sum())
    thr = args.thr
    model = str(d["power_model"]) if "power_model" in d.files else "?"

    # ------------------------------------------------ per cycle
    cols = {"cycle": np.arange(ncyc)}
    for p in PROXIES:
        x = d[p].astype(np.float64)
        cols[p + "_mean_fixed"] = x[lab == 0].mean(axis=0)
        cols[p + "_mean_random"] = x[lab == 1].mean(axis=0)
    tot = d["P_tot"].astype(np.float64)
    gl = d["P_glitch"].astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        cols["glitch_share"] = np.where(tot.mean(axis=0) > 0, gl.mean(axis=0) / tot.mean(axis=0), 0.0)
    for p in PROXIES:
        x = d[p].astype(np.float64)
        cols[p + "_t1"] = t1(x, lab)
        cols[p + "_t2"] = t2(x, lab)
    bv, bp = bivariate(tot, lab)
    cols["P_tot_biv_max_t"] = bv
    cols["P_tot_biv_partner_cycle"] = bp

    names = list(cols)
    with open(args.out + "__cycle_log.csv", "w") as f:
        f.write("# %s | %s | %d fixed + %d random traces | %s\n"
                % (os.path.basename(args.npz), model, nF, nR, "NULL dataset" if args.null else "fixed vs random"))
        f.write("# energies in fJ per cycle; t1 = 1st-order t, t2 = 2nd-order univariate t, "
                "biv = bivariate 2nd-order (P_tot)\n")
        f.write(",".join(names) + "\n")
        for c in range(ncyc):
            f.write(",".join(("%d" % cols[k][c]) if k in ("cycle", "P_tot_biv_partner_cycle")
                             else "%.6g" % cols[k][c] for k in names) + "\n")

    # ------------------------------------------------ per block
    have_blocks = "P_block" in d.files
    if have_blocks:
        B = d["P_block"]                               # trace x block x cycle
        bnames = [str(x) for x in d["block_names"]]
        bt1 = np.zeros((len(bnames), ncyc)); bt2 = np.zeros((len(bnames), ncyc))
        with open(args.out + "__cycle_blocks.csv", "w") as f:
            f.write("cycle,block,mean_fixed,mean_random,t1,t2\n")
            for k, bn in enumerate(bnames):
                x = B[:, k, :].astype(np.float64)
                bt1[k], bt2[k] = t1(x, lab), t2(x, lab)
                mf, mr = x[lab == 0].mean(axis=0), x[lab == 1].mean(axis=0)
                for c in range(ncyc):
                    f.write("%d,%s,%.6g,%.6g,%.4f,%.4f\n" % (c, bn, mf[c], mr[c], bt1[k, c], bt2[k, c]))

    # ------------------------------------------------ plain summary
    L = []
    L.append("Cycle-by-cycle leak report: %s" % os.path.basename(args.npz))
    L.append("Power model : %s" % model)
    L.append("Traces      : %d fixed + %d random%s" % (nF, nR, "  (NULL dataset: every |t| should stay below %.1f)" % thr if args.null else ""))
    L.append("Threshold   : |t| > %.1f" % thr)
    L.append("")
    for p in PROXIES:
        a1, a2 = np.abs(cols[p + "_t1"]), np.abs(cols[p + "_t2"])
        L.append("%-9s max |t| 1st order %6.2f (cycle %3d)   2nd order univariate %6.2f (cycle %3d)"
                 % (p, a1.max(), a1.argmax(), a2.max(), a2.argmax()))
    L.append("P_tot     max |t| bivariate %6.2f (cycles %d and %d)"
             % (bv.max(), bv.argmax(), bp[bv.argmax()]))
    L.append("")
    hits = []
    for c in range(ncyc):
        tests = []
        for p in PROXIES:
            if abs(cols[p + "_t1"][c]) > thr:
                tests.append("%s 1st %.1f" % (p, cols[p + "_t1"][c]))
            if abs(cols[p + "_t2"][c]) > thr:
                tests.append("%s 2nd %.1f" % (p, cols[p + "_t2"][c]))
        if bv[c] > thr:
            tests.append("P_tot bivariate %.1f with cycle %d" % (bv[c], bp[c]))
        if tests:
            hits.append((c, tests))
    if not hits:
        L.append("No cycle crosses |t| = %.1f in any test." % thr)
    else:
        L.append("%d cycle(s) cross |t| = %.1f:" % (len(hits), thr))
        for c, tests in hits:
            L.append("")
            L.append("cycle %d: %s" % (c, "; ".join(tests)))
            L.append("   energy fixed / random (fJ): P_reg %.1f / %.1f, P_comb %.1f / %.1f, "
                     "glitch share %.0f %%"
                     % (cols["P_reg_mean_fixed"][c], cols["P_reg_mean_random"][c],
                        cols["P_comb_mean_fixed"][c], cols["P_comb_mean_random"][c],
                        100 * cols["glitch_share"][c]))
            if "P_switch" in PROXIES and (abs(cols["P_tot_t1"][c]) > thr or abs(cols["P_tot_t2"][c]) > thr):
                if abs(cols["P_switch_t1"][c]) <= thr and abs(cols["P_switch_t2"][c]) <= thr:
                    L.append("   -> P_tot leaks but the wire-switching part (P_switch) does not: "
                             "this leak comes from the cells' INTERNAL energy")
            if abs(cols["P_tot_t1"][c]) > thr or abs(cols["P_tot_t2"][c]) > thr:
                if abs(cols["P_func_t1"][c]) <= thr and abs(cols["P_func_t2"][c]) <= thr:
                    L.append("   -> P_tot leaks but the glitch-free part (P_func) does not: "
                             "this leak comes from GLITCHES")
            if have_blocks:
                score = np.maximum(np.abs(bt1[:, c]), np.abs(bt2[:, c]))
                order = np.argsort(-score)[:args.top]
                L.append("   blocks with the largest |t| in this cycle (1st / 2nd order):")
                for k in order:
                    if score[k] > 0:
                        L.append("      %-40s %7.2f / %7.2f" % (bnames[k], bt1[k, c], bt2[k, c]))
    with open(args.out + "__leak_report.txt", "w") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L[:12]))
    print("[cycle_report] wrote %s__cycle_log.csv%s, %s__leak_report.txt"
          % (args.out, ", __cycle_blocks.csv" if have_blocks else "", args.out))


if __name__ == "__main__":
    main()
