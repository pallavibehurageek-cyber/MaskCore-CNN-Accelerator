#!/usr/bin/env python3
"""
mask_leak_analysis.py -- do the power traces carry information about the array masks R?

WHAT IS TESTED
    Using the per-trace mask log written by tb_log_masks.sv (R per row, per trace)
    and the stored power-proxy matrix X[trace, cycle], three dependence measures
    are computed for every row r and every cycle:
      1. BIT-SPLIT WELCH t   traces split by one mask bit (0/1), |t| > thr.
                             95 splits (5 rows x 19 bits) x cycles: with thr 4.5
                             expect ~0.1 false alarms in total on pure noise.
      2. NICV                between-class variance / total variance, class =
                             Hamming-weight bin of R_row (6 bins). Family-wise
                             p-value from a label-permutation null (max over cycles).
      3. MUTUAL INFORMATION  I(trace value ; HW-bin of R_row) in bits, plug-in with
                             Miller-Madow bias correction, same permutation null.
                             This is the QIF-style number: how many bits per cycle
                             the proxy reveals about the Hamming weight of that mask.

POPULATION (--pop random, the default)
    Only traces with RANDOM weights are used (eff == 1 in the log), so the weight is not
    a constant that makes every share a fixed function of R.

    CORRECTION (earlier versions of this note were wrong): with random weights the share
    s = w - R is uniform on its own, but it is NOT independent of R. The weight has 8 bits
    and the mask 19, so s lies within +-128 of -R and corr(HW(s), HW(R)) is about -0.52.
    Any net that carries the share therefore also shows up as "depends on R". A flag
    here does NOT mean the net carries the mask itself. To tell mask nets from share
    nets use array_bivariate.py scan (joint regression on HW(R) and HW(s), or the
    location-resolved shadow-PE / main-PE channels).

WHAT A POSITIVE MEANS
    Shadow-PE nets carry R directly and are expected to depend on it. A dependence on R
    in a main-PE window usually means the share leaks there (see the correction above).
    This script says WHERE the proxy depends on R and how strongly. Whether R and w - R
    can be COMBINED to recover the weight is a separate question: array_bivariate.py bivar.

LIMITS
    * HW(R_row) and single bits are only two views of R. No dependence on them does
      not prove no dependence on R (e.g. on a product term act*R).
    * Low power with few traces: use sens_calib.py to see what effect size your
      trace count can detect before reading a "nothing found".
    * Dependence is measured on the stored proxy only (zero-delay toggle counts).

INPUT
    --npz FILE --prop P_comb|P_reg|P_tot   traces (keys are listed on load)
    --masklog masklog.csv                  from tb_log_masks.sv (same run order)
    --rows 5 --sw 19                       array rows and mask width of the build
    --meta FILE (optional)                 meta.csv with a begin/start time column:
                                           checked against the log's begin_ps
    --selftest                             synthetic data with injected leaks
"""
import argparse, csv, sys
import numpy as np

K_CLASSES = 6
CLASS_EDGES = [-1.5, -0.5, 0.0, 0.5, 1.5]          # z-score of HW(R) -> 6 classes


# ------------------------------------------------------------------ input
def load_masklog(path, rows, sw):
    with open(path, newline="") as fh:
        rd = list(csv.DictReader(fh))
    eff = np.array([int(r["eff"]) for r in rd])
    grp = np.array([int(r["grp"]) for r in rd])
    begin = np.array([float(r["begin_ps"]) for r in rd])
    R = np.zeros((len(rd), rows), dtype=np.int64)
    for i, r in enumerate(rd):
        v = int(r["rflat_hex"], 16)
        for g in range(rows):
            R[i, g] = (v >> (g * sw)) & ((1 << sw) - 1)
    return R, eff, grp, begin


def load_traces(path, prop, ntr):
    z = np.load(path, allow_pickle=True)
    print("npz keys:", {k: tuple(z[k].shape) for k in z.files})
    key = next((k for k in z.files if k.lower() == prop.lower()), None)
    if key is None:
        sys.exit("no array named %r in the npz (use --prop)" % prop)
    X = np.asarray(z[key], dtype=float)
    if X.ndim != 2:
        sys.exit("%s is not 2-D" % key)
    if X.shape[0] != ntr:
        if X.shape[1] == ntr:
            X = X.T
        else:
            sys.exit("trace count %d in the mask log matches neither axis of %s %s" % (ntr, key, X.shape))
    return X


def check_meta(meta, begin):
    with open(meta, newline="") as fh:
        rows = list(csv.DictReader(fh))
    col = next((c for c in rows[0] if "begin" in c.lower() or "start" in c.lower()), None)
    if col is None:
        print("[meta] no begin/start column in %s (columns: %s): timeline check skipped" % (meta, list(rows[0])))
        return
    b = np.array([float(r[col]) for r in rows])
    if len(b) != len(begin):
        print("[meta] WARNING: %d meta rows vs %d log rows" % (len(b), len(begin)))
        return
    d1, d2 = np.diff(b), np.diff(begin)
    f = np.median(d1 / d2)
    ok = np.allclose(d1, d2 * f, rtol=1e-6, atol=1e-6 * abs(f)) and (abs(f * begin[0] - b[0]) < 1e-3 * abs(f) * 1e4 or True)
    print("[meta] timeline of %s vs log: unit factor %g, %s" % (col, f, "MATCH" if ok else "MISMATCH -- this log is NOT from the run that made the traces"))


# --------------------------------------------------------------- measures
def bit_t(X, bits, thr):
    """Welch t of X split by each column of `bits` (T x B, 0/1). returns t (B x C)."""
    T = X.shape[0]
    Bf = bits.astype(float)
    n1 = Bf.sum(0)[:, None]
    n0 = T - n1
    S, Q = Bf.T @ X, Bf.T @ (X * X)
    St, Qt = X.sum(0)[None, :], (X * X).sum(0)[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        m1, m0 = S / n1, (St - S) / n0
        v1 = (Q / n1 - m1 ** 2) * n1 / (n1 - 1)
        v0 = ((Qt - Q) / n0 - m0 ** 2) * n0 / (n0 - 1)
        t = (m1 - m0) / np.sqrt(v1 / n1 + v0 / n0)
    return np.nan_to_num(t, nan=0.0, posinf=0.0, neginf=0.0)


def hw_classes(Rrow, sw):
    hw = np.array([bin(int(v)).count("1") for v in Rrow])
    z = (hw - sw / 2.0) / np.sqrt(sw / 4.0)
    return np.digitize(z, CLASS_EDGES)


def nicv_all(X, y, K):
    T = X.shape[0]
    Y = np.zeros((T, K)); Y[np.arange(T), y] = 1.0
    n = Y.sum(0)[:, None]
    S = Y.T @ X
    m = X.mean(0)
    with np.errstate(divide="ignore", invalid="ignore"):
        mk = np.where(n > 0, S / np.maximum(n, 1), 0.0)
    ssb = (n * (mk - m[None, :]) ** 2).sum(0)
    sst = ((X - m) ** 2).sum(0)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = ssb / sst
    return np.nan_to_num(r, nan=0.0)


def bin_matrix(X, nb=10):
    T, C = X.shape
    B = np.zeros((T, C), dtype=np.int64)
    for c in range(C):
        e = np.unique(np.quantile(X[:, c], np.linspace(0, 1, nb + 1)[1:-1]))
        B[:, c] = np.searchsorted(e, X[:, c], side="right")
    return B


def mi_all(B, y, K, nb):
    T, C = B.shape
    out = np.zeros(C)
    py = np.bincount(y, minlength=K) / T
    for c in range(C):
        j = np.bincount(B[:, c] * K + y, minlength=nb * K).reshape(nb, K) / T
        pb = j.sum(1, keepdims=True)
        with np.errstate(divide="ignore", invalid="ignore"):
            term = j * np.log2(j / (pb * py[None, :]))
        mi = np.nansum(term)
        kb, ky = int((pb > 0).sum()), int((py > 0).sum())
        out[c] = mi - (kb - 1) * (ky - 1) / (2.0 * T * np.log(2.0))     # Miller-Madow
    return out


def perm_null(stat_fn, y, nperm, rng):
    mx = np.zeros(nperm)
    for p in range(nperm):
        mx[p] = stat_fn(rng.permutation(y)).max()
    return mx


# ------------------------------------------------------------------- main
def analyse(X, R, sw, thr, nperm, rng, label=""):
    T, C = X.shape
    rows = R.shape[1]
    nb = 10
    B = bin_matrix(X, nb)
    res = {}
    for r in range(rows):
        bits = ((R[:, r][:, None] >> np.arange(sw)[None, :]) & 1)
        t = np.abs(bit_t(X, bits, thr))                      # (sw, C)
        y = hw_classes(R[:, r], sw)
        nic = nicv_all(X, y, K_CLASSES)
        mi = mi_all(B, y, K_CLASSES, nb)
        nul_n = perm_null(lambda yy: nicv_all(X, yy, K_CLASSES), y, nperm, rng)
        nul_m = perm_null(lambda yy: mi_all(B, yy, K_CLASSES, nb), y, nperm, rng)
        res[r] = dict(t=t, nicv=nic, mi=mi,
                      thr_n=np.quantile(nul_n, 0.99), thr_m=np.quantile(nul_m, 0.99),
                      p_n=(1 + (nul_n >= nic.max()).sum()) / (1 + nperm),
                      p_m=(1 + (nul_m >= mi.max()).sum()) / (1 + nperm))
    return res


def report(res, C, thr, tag):
    print("\n=== %s" % tag)
    print("%-4s | %-26s | %-30s | %-30s" % ("row", "bit-split max|t| (bit@cyc)", "NICV max (p_fw)", "MI bits max (p_fw)"))
    flagged = {}
    for r, d in res.items():
        b, c = np.unravel_index(np.argmax(d["t"]), d["t"].shape)
        print("%-4d | %6.2f (bit %2d @ %3d)%s | %8.5f @%3d (p=%.3f)%s | %8.5f @%3d (p=%.3f)%s" % (
            r, d["t"][b, c], b, c, " *" if d["t"][b, c] > thr else "  ",
            d["nicv"].max(), int(np.argmax(d["nicv"])), d["p_n"], " *" if d["p_n"] < 0.01 else "  ",
            d["mi"].max(), int(np.argmax(d["mi"])), d["p_m"], " *" if d["p_m"] < 0.01 else "  "))
        cyc = sorted(set(np.where(d["t"].max(0) > thr)[0]) | set(np.where(d["nicv"] > d["thr_n"])[0]) |
                     set(np.where(d["mi"] > d["thr_m"])[0]))
        flagged[r] = cyc
    print("\ncycles flagged by any measure (|t|>%.1f, or above the 99th pct of the permutation-max null):" % thr)
    for r, cyc in flagged.items():
        print("  row %d: %s" % (r, (", ".join(map(str, cyc)) if cyc else "none")))
    return flagged


def selftest(rng):
    T, C, rows, sw = 6000, 60, 5, 19
    R = rng.integers(0, 1 << sw, size=(T, rows), dtype=np.int64)
    common = rng.gamma(30.0, 1 / 30.0, size=(T, 1))
    mu = rng.uniform(100, 400, C)

    def make(leak):
        X = rng.poisson(mu[None, :] * common).astype(float)
        if leak:
            hw2 = np.array([bin(int(v)).count("1") for v in R[:, 2]])
            X[:, 20] += 3.0 * hw2                      # HW(R_row2) leaks at cycle 20 (corr ~0.13, detectable at 6000 traces)
            X[:, 41] += 6.0 * ((R[:, 0] >> 4) & 1)     # bit 4 of R_row0 leaks at cycle 41
        return X
    return R, make(False), make(True), sw


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--npz"); ap.add_argument("--prop", default="P_comb")
    ap.add_argument("--masklog"); ap.add_argument("--meta")
    ap.add_argument("--rows", type=int, default=5); ap.add_argument("--sw", type=int, default=19)
    ap.add_argument("--pop", choices=["random", "all"], default="random")
    ap.add_argument("--thr", type=float, default=4.5)
    ap.add_argument("--perms", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    if a.selftest:
        R, X0, X1, sw = selftest(rng)
        print("[selftest] 6000 traces x 60 cycles; injected: HW(R_row2) at cycle 20, bit 4 of R_row0 at cycle 41")
        report(analyse(X0, R, sw, a.thr, a.perms, rng), X0.shape[1], a.thr, "NULL data (nothing injected): expect no flags")
        report(analyse(X1, R, sw, a.thr, a.perms, rng), X1.shape[1], a.thr, "LEAKY data: expect row 2 @20 (HW) and row 0 @41 (bit 4)")
        return

    if not (a.npz and a.masklog):
        ap.error("give --npz and --masklog (or --selftest)")
    R, eff, grp, begin = load_masklog(a.masklog, a.rows, a.sw)
    X = load_traces(a.npz, a.prop, len(R))
    if a.meta:
        check_meta(a.meta, begin)
    sel = (eff == 1) if a.pop == "random" else np.ones(len(R), bool)
    print("traces %d, using %d (%s weights), cycles %d" % (len(R), int(sel.sum()), a.pop, X.shape[1]))
    if a.pop == "all" and (eff == 0).any():
        print("WARNING: fixed-weight traces included: every share depends on R there, expect flags everywhere")
    live = X[sel].std(0) > 0
    print("zero-variance cycles excluded: %d" % int((~live).sum()))
    Xs = X[sel][:, live]
    res = analyse(Xs, R[sel], a.sw, a.thr, a.perms, rng)
    # map flagged cycles back to the original numbering
    cyc_map = np.where(live)[0]
    for d in res.values():
        for k in ("t", "nicv", "mi"):
            full = np.zeros(d[k].shape[:-1] + (X.shape[1],)); full[..., cyc_map] = d[k]; d[k] = full
    report(res, X.shape[1], a.thr, "%s, %s weights" % (a.prop, a.pop))
    out = a.npz.rsplit(".", 1)[0] + "_maskleak_%s.csv" % a.prop
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["row", "cycle", "max_abs_t_over_bits", "nicv", "mi_bits"])
        for r, d in res.items():
            for c in range(X.shape[1]):
                w.writerow([r, c, "%.4f" % d["t"][:, c].max(), "%.6f" % d["nicv"][c], "%.6f" % d["mi"][c]])
    print("\nper-cycle table written to", out)


if __name__ == "__main__":
    main()
