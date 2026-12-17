#!/usr/bin/env python3
"""
array_bivariate.py -- bivariate 2nd-order analysis of the masked array: R (mask) x (w - R) (share).

SETTING
    Weights are the secret, activations fixed. Array row r stores, for PE (r,c),
        s[r,c] = sext8(w[r,c]) - R[r]   (mod 2^SW),   mask R[r] one per row per tile
    (verified on the RTL: PE(r,c).wt_reg == sext(w[r*5+c]) - R[r] in 300/300 cases).
    The mask R[r] also drives the shadow PE of row r directly.

    IMPORTANT: s is NOT independent of R. The weight has 8 bits, the mask 19, so
    s = w - R ~ -R (within +-128). Even with random weights corr(HW(s), HW(R)) = -0.52.
    Consequences:
      * any window where the share leaks also looks like "the mask leaks";
        windows must be ATTRIBUTED (R, s, or both), not just detected (sub-command scan);
      * Cov(HW(R), HW(w - R)) depends on the weight (about -1.7 .. -4.7 over w), which
        is exactly what a bivariate (2nd-order) test sees.
    (An earlier note in mask_leak_analysis.py said "w - R is independent of R with
    random weights". That is wrong for this design; the first-order mask scan there is
    still valid as a detector, but its attribution statement is not.)

SUB-COMMANDS
    scan     Which cycles depend on R and which on s?  Joint OLS of every cycle on the
             Hamming weights of all 5 masks and all 25 shares (random-weights traces
             only). Reports per-regressor t, classifies each cycle R-only / s-only /
             both, and replicates on a held-out half (--split) so the windows are not
             selected and confirmed on the same data.
    bivar    Bivariate fixed-vs-random weights test: per-group centered product
             Z = (x_i - mean_g)(x_j - mean_g), Welch t on Z between the groups (the same
             statistic as run_tvla_second_order_per_proxy.py).  Family-wise p-value by
             label permutation (max |t| over all tested pairs).  --full tests every cycle
             pair, which needs no window choice at all.  Also reports univariate 1st/2nd-order
             |t| at the cycles involved (a dirty cycle confounds the bivariate result) and,
             with --predict, the covariance contrast PREDICTED from the single-share
             leakage models next to the measured one.
    selftest Synthetic data with a known injected bivariate leak and a null.

INPUT
    --npz FILE        traces (keys: P_tot / P_reg / P_comb / Pch from vcd_to_npz.py, or your own)
    --masklog FILE    masklog.csv from tb_log_masks.sv (weights w0..w24, rflat_hex, eff)
    --prop NAME       P_tot | P_reg | P_comb | main (sum of the 25 main PEs) | shadow (sum of
                      the 5 shadow PEs) | pe:R,C | sh:R   (main/shadow/pe/sh need Pch)
    --rows 5 --cols 5 --sw 19
"""
import argparse, csv, sys
import numpy as np

ROWS, COLS, SW = 5, 5, 19


# ----------------------------------------------------------------- input
def popcount(a):
    a = np.asarray(a, dtype=np.int64)
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(a.astype(np.uint64)).astype(np.float64)
    lut = np.array([bin(i).count("1") for i in range(1 << 16)], dtype=np.uint8)
    return (lut[a & 0xFFFF].astype(np.int64) + lut[(a >> 16) & 0xFFFF]).astype(np.float64)


def load_masklog(path, rows, cols, sw):
    with open(path, newline="") as fh:
        rd = list(csv.DictReader(fh))
    T = len(rd)
    w = np.array([[int(r["w%d" % i]) for i in range(rows * cols)] for r in rd], dtype=np.int64)
    eff = np.array([int(r["eff"]) for r in rd])
    R = np.zeros((T, rows), dtype=np.int64)
    for t, r in enumerate(rd):
        v = int(r["rflat_hex"], 16)
        for g in range(rows):
            R[t, g] = (v >> (g * sw)) & ((1 << sw) - 1)
    return w, R, eff


def shares(w, R, rows, cols, sw):
    M = (1 << sw) - 1
    Rrep = np.repeat(R, cols, axis=1)                  # PE (r,c) -> index r*cols+c uses R[r]
    return (w - Rrep) & M


def load_series(path, prop, ntr):
    z = np.load(path, allow_pickle=True)
    keys = {k: tuple(z[k].shape) for k in z.files}
    p = prop.lower()
    if p in ("main", "shadow") or p.startswith("pe:") or p.startswith("sh:"):
        if "Pch" not in z.files:
            sys.exit("--prop %s needs the Pch array (vcd_to_npz.py); keys: %s" % (prop, keys))
        P = z["Pch"].astype(np.float64)               # (T, C, 30)
        if p == "main":
            X = P[:, :, :ROWS * COLS].sum(2)
        elif p == "shadow":
            X = P[:, :, ROWS * COLS:].sum(2)
        elif p.startswith("pe:"):
            r, c = (int(x) for x in p[3:].split(","))
            X = P[:, :, r * COLS + c]
        else:
            X = P[:, :, ROWS * COLS + int(p[3:])]
    else:
        key = next((k for k in z.files if k.lower() == p), None)
        if key is None:
            sys.exit("no array %r in the npz; keys: %s" % (prop, keys))
        X = np.asarray(z[key], dtype=np.float64)
        if X.ndim != 2:
            sys.exit("%s is not 2-D" % key)
        if X.shape[0] != ntr and X.shape[1] == ntr:
            X = X.T
    if X.shape[0] != ntr:
        sys.exit("npz has %d traces, mask log has %d" % (X.shape[0], ntr))
    return X


# ------------------------------------------------------------------ OLS scan
def regressors(w, R, rows, cols, sw):
    s = shares(w, R, rows, cols, sw)
    return np.hstack([np.ones((len(w), 1)), popcount(R), popcount(s)]), s     # 1 + 5 + 25


def ols(Z, X):
    """OLS of every column of X on Z. returns beta (K,C), t (K,C), r2 (C,)"""
    T, K = Z.shape
    ZtZ = Z.T @ Z
    inv = np.linalg.inv(ZtZ)
    B = inv @ (Z.T @ X)
    res = X - Z @ B
    s2 = (res ** 2).sum(0) / (T - K)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = B / np.sqrt(np.outer(np.diag(inv), s2))
        sst = ((X - X.mean(0)) ** 2).sum(0)
        r2 = 1 - (res ** 2).sum(0) / sst
    return B, np.nan_to_num(t), np.nan_to_num(r2)


def live_cycles(X, frac=0.01, minn=10):
    """cycles with real variation: at least max(10, 1%) of the traces differ from the median value.
    A cycle that is constant except for one or two outlier traces gives meaningless t-statistics."""
    med = np.median(X, axis=0)
    return (X != med).sum(0) >= max(minn, int(frac * X.shape[0]))


def ranges(cyc):
    cyc = sorted(cyc)
    out, start, prev = [], None, None
    for c in cyc:
        if start is None:
            start = prev = c
        elif c == prev + 1:
            prev = c
        else:
            out.append((start, prev)); start = prev = c
    if start is not None:
        out.append((start, prev))
    return ", ".join("%d" % a if a == b else "%d-%d" % (a, b) for a, b in out) or "none"


def classify(t, thr):
    tR = np.abs(t[1:1 + ROWS]).max(0)
    tS = np.abs(t[1 + ROWS:]).max(0)
    return tR, tS, np.where((tR > thr) & (tS > thr), "both", np.where(tR > thr, "R", np.where(tS > thr, "s", "")))


def cmd_scan(a, w, R, eff, X):
    sel = np.where(eff == 1)[0]
    Z, _ = regressors(w[sel], R[sel], ROWS, COLS, SW)
    Xs = X[sel]
    live = live_cycles(Xs)
    print("random-weights traces used: %d, live cycles %d/%d (near-constant cycles are excluded: their t is meaningless)" % (len(sel), int(live.sum()), X.shape[1]))
    if a.split:
        h1, h2 = np.arange(len(sel)) < len(sel) // 2, np.arange(len(sel)) >= len(sel) // 2
        B1, t1, r21 = ols(Z[h1], Xs[h1]); B2, t2, r22 = ols(Z[h2], Xs[h2])
        tR1, tS1, cl1 = classify(t1, a.thr)
        cl1 = np.where(live, cl1, "")
        tR2, tS2, _ = classify(t2, a.thr)
        print("\nwindows selected on the FIRST half (%d traces), replicated on the SECOND half (%d):" % (h1.sum(), h2.sum()))
        print("  cycle | half-1 class (tR / tS)   | half-2 tR / tS")
        for c in np.where(cl1 != "")[0]:
            ok = (tR2[c] > a.thr / 2 if cl1[c] in ("R", "both") else True) and (tS2[c] > a.thr / 2 if cl1[c] in ("s", "both") else True)
            print("  %5d | %-5s (%5.1f / %5.1f)    | %5.1f / %5.1f  %s" % (c, cl1[c], tR1[c], tS1[c], tR2[c], tS2[c], "replicated" if ok else "NOT replicated"))
        B, t, r2 = ols(Z, Xs)
        _, _, cl = classify(t, a.thr)
    else:
        B, t, r2 = ols(Z, Xs)
        tR, tS, cl = classify(t, a.thr)
    tR, tS, cl = classify(t, a.thr)
    cl = np.where(live, cl, "")
    print("\nfull random-weights set (%d traces), |t| > %.1f on the Hamming weight of:" % (len(sel), a.thr))
    print("  R-only cycles : %s" % ranges(np.where(cl == "R")[0]))
    print("  s-only cycles : %s" % ranges(np.where(cl == "s")[0]))
    print("  both          : %s" % ranges(np.where(cl == "both")[0]))
    print("  (model fit R^2 at flagged cycles: median %.3f, max %.3f)" % (
        np.median(r2[cl != ""]) if (cl != "").any() else 0, r2[cl != ""].max() if (cl != "").any() else 0))
    if a.verbose:
        print("\n cycle |  class |  max|t_R| (row) | max|t_s| (r,c) | R^2")
        for c in np.where(cl != "")[0]:
            ir = int(np.argmax(np.abs(t[1:1 + ROWS, c]))); isx = int(np.argmax(np.abs(t[1 + ROWS:, c])))
            print(" %5d | %-6s | %6.1f (%d)       | %6.1f (%d,%d)     | %.3f" % (c, cl[c], tR[c], ir, tS[c], isx // COLS, isx % COLS, r2[c]))
    return B, t


# ------------------------------------------------------------------ bivariate
def group_stats(Xg, A, Bc):
    """centered product mean / var for pair set A x Bc within one group"""
    C = Xg - Xg.mean(0)
    CA, CB = C[:, A], C[:, Bc]
    n = Xg.shape[0]
    m = CA.T @ CB / n
    e2 = (CA ** 2).T @ (CB ** 2) / n
    return m, e2 - m ** 2, n


def biv_t(X, lab, A, Bc):
    mf, vf, nf = group_stats(X[lab == 0], A, Bc)
    mr, vr, nr = group_stats(X[lab == 1], A, Bc)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (mf - mr) / np.sqrt(vf / nf + vr / nr)
    return np.nan_to_num(t), mf, mr, vf, vr, nf, nr


def uni_t(X, lab):
    """first-order and univariate second-order (centered square) Welch t per cycle"""
    out = []
    for order in (1, 2):
        g = []
        for k in (0, 1):
            Xg = X[lab == k]
            v = Xg if order == 1 else (Xg - Xg.mean(0)) ** 2
            g.append((v.mean(0), v.var(0, ddof=1), len(v)))
        with np.errstate(divide="ignore", invalid="ignore"):
            out.append(np.nan_to_num((g[0][0] - g[1][0]) / np.sqrt(g[0][1] / g[0][2] + g[1][1] / g[1][2])))
    return out


def parse_win(s, C):
    if s in ("all", ""):
        return np.arange(C)
    parts = []
    for tok in s.split(","):
        a, b = tok.split(":")
        parts.append(np.arange(int(a), int(b)))
    return np.concatenate(parts)


def model_cov(beta_i, beta_j, w_rows, rng, M=200000):
    """covariance of two model samples x_i = beta_i . h, x_j = beta_j . h  (h = 30 HW regressors)
       for given weights (None = random weights), by Monte Carlo over the masks."""
    R = rng.integers(0, 1 << SW, size=(M, ROWS), dtype=np.int64)
    if w_rows is None:
        w = rng.integers(-128, 128, size=(M, ROWS * COLS), dtype=np.int64)
    else:
        w = np.tile(w_rows[None, :], (M, 1))
    Zm, _ = regressors(w, R, ROWS, COLS, SW)
    H = Zm[:, 1:]
    Sg = np.cov(H.T)
    return beta_i @ Sg @ beta_j


def cmd_bivar(a, w, R, eff, X):
    T, C = X.shape
    lab = eff.astype(int)
    lv = live_cycles(X)
    live = np.where(lv)[0]
    C1 = a.C1 if a.propB else C
    if a.propB:
        A = np.intersect1d(parse_win(a.winA, C1), live[live < C1])
        Bc = C1 + np.intersect1d(parse_win(a.winB, C - C1), live[live >= C1] - C1)
        full = False
        if a.full:
            A, Bc = live[live < C1], live[live >= C1]
    else:
        A = np.intersect1d(parse_win(a.winA, C), live)
        Bc = np.intersect1d(parse_win(a.winB, C), live)
        full = a.full
        if full:
            A = Bc = live
    lbl = (lambda c: "%s:%d" % (a.prop, c) if c < C1 else "%s:%d" % (a.propB, c - C1)) if a.propB else (lambda c: "%d" % c)
    print("traces: %d fixed-weights, %d random-weights; cycles in A %d, in B %d%s" % (
        (lab == 0).sum(), (lab == 1).sum(), len(A), len(Bc), "  (full pair grid, i<j)" if full else ""))
    t, mf, mr, vf, vr, nf, nr = biv_t(X, lab, A, Bc)
    mask = np.ones_like(t, dtype=bool)
    if full:
        mask = A[:, None] < Bc[None, :]
    tm = np.where(mask, np.abs(t), 0.0)
    rng = np.random.default_rng(a.seed)
    nul = np.zeros(a.perms)
    for p in range(a.perms):
        lp = rng.permutation(lab)
        tp = biv_t(X, lp, A, Bc)[0]
        nul[p] = np.where(mask, np.abs(tp), 0.0).max()
    crit = np.quantile(nul, 0.99)
    k = np.unravel_index(np.argsort(tm, axis=None)[::-1][:a.top], tm.shape)
    best = tm.max()
    print("\nfamily-wise null over %d pairs x %d permutations: 99th percentile of max|t| = %.2f, mean %.2f" % (
        int(mask.sum()), a.perms, crit, nul.mean()))
    print("observed max |t| = %.2f   family-wise p = %.4f  %s" % (
        best, (1 + (nul >= best).sum()) / (1 + a.perms), "DETECTED" if best > crit else "not detected"))
    print("pairs above the 99th-pct threshold: %d of %d" % (int((tm > crit).sum()), int(mask.sum())))

    u1, u2 = uni_t(X, lab)
    print("\ntop %d pairs (cycle_i in A, cycle_j in B):" % a.top)
    hdr = "  i            j            |t_biv|  | uni-1st |t| i / j | uni-2nd |t| i / j"
    if a.predict:
        hdr += " | meas dCov  pred dCov   t_pred"
    print(hdr)

    pred = None
    if a.predict:
        sel = np.where(eff == 1)[0]
        Zr, _ = regressors(w[sel], R[sel], ROWS, COLS, SW)
        Bt, _, r2 = ols(Zr, X[sel])
        wf = w[eff == 0][0]
        assert (w[eff == 0] == wf).all(), "fixed-weights traces do not share one weight set"
    rows_out = []
    for i, j in zip(*k):
        ci, cj = A[i], Bc[j]
        line = "%-12s %-12s %8.2f | %7.2f / %-7.2f | %7.2f / %-7.2f" % (lbl(ci), lbl(cj), tm[i, j], abs(u1[ci]), abs(u1[cj]), abs(u2[ci]), abs(u2[cj]))
        if a.predict:
            bi, bj = Bt[1:, ci], Bt[1:, cj]
            pf = model_cov(bi, bj, wf, rng); pr = model_cov(bi, bj, None, rng)
            dmeas = mf[i, j] - mr[i, j]
            se = np.sqrt(vf[i, j] / nf + vr[i, j] / nr)
            line += " | %9.2f %9.2f %8.2f" % (dmeas, pf - pr, (pf - pr) / se)
            rows_out.append((dmeas, pf - pr))
        print(line)
    dirty = [c for c in set(A.tolist()) | set(Bc.tolist()) if abs(u1[c]) > 4.5 or abs(u2[c]) > 4.5]
    print("\nunivariate-dirty cycles inside the tested set (|t|>4.5 first or second order, fixed vs random): %s" % (", ".join(lbl(c) for c in sorted(dirty)) or "none"))
    if dirty:
        print("  -> a bivariate hit that involves one of these can be explained by that single cycle's own weight")
        print("     dependence (common-mode), not by combining R and w-R. Re-run with those cycles removed.")
    if a.predict and len(rows_out) > 2 and best > crit:
        d = np.array(rows_out)
        print("\nmechanism check on the top pairs: measured dCov vs predicted dCov: corr %.2f, slope %.2f (1 = fully explained"
              " by R x (w-R) Hamming-weight leakage)" % (np.corrcoef(d[:, 0], d[:, 1])[0, 1], (d[:, 0] @ d[:, 1]) / (d[:, 1] @ d[:, 1])))
    n_req = (T * (crit / best) ** 2) if best > 0 else float("inf")
    print("\ntraces needed for the best pair to cross the family-wise threshold (scales as t^2): about %.0f (have %d)" % (n_req, T))


# ------------------------------------------------------------------ selftest
def synth(T=6000, leak=True, seed=3):
    rng = np.random.default_rng(seed)
    secret = rng.integers(-128, 128, ROWS * COLS)
    secret[2 * COLS + 1] = 100                  # Cov(HW(R),HW(w-R)) is about -1.7 for w=100 vs about -3.4 on average
    eff = rng.permutation(np.r_[np.zeros(T // 2, int), np.ones(T - T // 2, int)])
    w = np.where(eff[:, None] == 1, rng.integers(-128, 128, (T, ROWS * COLS)), secret[None, :])
    R = rng.integers(0, 1 << SW, (T, ROWS), dtype=np.int64)
    s = shares(w, R, ROWS, COLS, SW)
    C = 40
    X = rng.normal(100, 2, (T, C))                       # quiet samples, like the weight-load window
    if leak:
        X[:, 5] += 2.0 * popcount(R[:, 2])               # mask window, row 2
        X[:, 22] += 2.0 * popcount(s[:, 2 * COLS + 1])   # share window, PE (2,1)
    return X, w, R, eff, secret


def cmd_selftest(a):
    for leak in (True, False):
        X, w, R, eff, sec = synth(leak=leak)
        print("\n======== selftest, injected leak: %s  (HW(R_2) at cycle 5, HW(s_2,1) at cycle 22; secret w_2,1 = %d)" % (leak, sec[2 * COLS + 1]))
        a.split, a.verbose = True, False
        cmd_scan(a, w, R, eff, X)
        a.winA, a.winB, a.full, a.predict, a.top, a.propB = "0:12", "12:40", False, True, 4, ""
        cmd_bivar(a, w, R, eff, X)


# ---------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scan", "bivar", "selftest"])
    ap.add_argument("--npz"); ap.add_argument("--masklog"); ap.add_argument("--prop", default="P_tot")
    ap.add_argument("--thr", type=float, default=4.5)
    ap.add_argument("--split", action="store_true", help="scan: select on the first half, replicate on the second")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--winA", default="all", help="bivar: cycles for sample i, e.g. 2:7")
    ap.add_argument("--winB", default="all", help="bivar: cycles for sample j, e.g. 25:70,90:100")
    ap.add_argument("--propB", default="", help="bivar: take the j-samples from this OTHER series (e.g. --prop shadow --propB main)")
    ap.add_argument("--full", action="store_true", help="bivar: every cycle pair i<j (no window choice)")
    ap.add_argument("--perms", type=int, default=300)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--predict", action="store_true")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "selftest":
        return cmd_selftest(a)
    if not (a.npz and a.masklog):
        ap.error("--npz and --masklog are required")
    w, R, eff = load_masklog(a.masklog, ROWS, COLS, SW)
    nz = np.load(a.npz, allow_pickle=True)
    ntr_npz = min(nz[k].shape[0] for k in nz.files if nz[k].ndim >= 2 and nz[k].shape[0] <= len(w) + 1000) if nz.files else len(w)
    if ntr_npz < len(w):
        print("note: npz has %d traces, mask log %d rows: using the first %d (a truncated run)" % (ntr_npz, len(w), ntr_npz))
        w, R, eff = w[:ntr_npz], R[:ntr_npz], eff[:ntr_npz]
    X = load_series(a.npz, a.prop, len(w))
    print("series %s: %d traces x %d cycles" % (a.prop, X.shape[0], X.shape[1]))
    a.C1 = X.shape[1]
    if a.cmd == "bivar" and a.propB:
        XB = load_series(a.npz, a.propB, len(w))
        print("second series %s: %d cycles (cycle j is taken from it)" % (a.propB, XB.shape[1]))
        X = np.hstack([X, XB])
    (cmd_scan if a.cmd == "scan" else cmd_bivar)(a, w, R, eff, X)


if __name__ == "__main__":
    main()
