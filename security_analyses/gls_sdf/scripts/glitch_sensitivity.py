#!/usr/bin/env python3
"""
glitch_sensitivity.py -- how small a leak would the GLITCH analysis have caught?

Same idea, same leak models and same detection rules as
../../protected/scripts/calibrate_sensitivity.py (it is imported, not copied),
applied to the gate-level glitch traces (energies in fJ) and evaluated at ONE
trace count only: all traces of the run (40000 = 20000 fixed + 20000 random).

A synthetic leak of KNOWN size is planted at a clean cycle (or a clean pair of
cycles), the exact detection rule of the main analysis is run on it many
times, and the fraction of runs that catch it is the detection probability.
The leak size where that reaches 95 % is the smallest reliably detectable leak.

Tests and leak models
  1st-order TVLA      shift   fixed group + Delta                     (main result)
                      hd      Hamming-distance style leak, mean difference Delta
                      spread  total Delta split over m neighbouring cycles
                      pitfall why the x-axis must be Delta, not a raw scale factor
  2nd-order univariate var    fixed group + (+a or -a, random sign): equal means,
                              variance larger by a^2
  2nd-order bivariate biv     two cycles c1, c2. Both groups get +a1 or -a1 at c1
                              and +a2 or -a2 at c2, so every single cycle looks the
                              same in both groups (same mean, same variance). In the
                              fixed group the two signs are EQUAL (the cycles move
                              together), in the random group they are independent:
                              only the covariance of the two cycles differs, by a1*a2.
                              Each cycle's leak is sized to its own spread
                              (a1 = k sigma1, a2 = k sigma2), so the curve does not
                              depend on how different the two spreads are.
                              x-axis: covariance difference / (sigma1 sigma2) = k^2
  ADLA                shift and var, the same planted leaks as above, so ADLA
                      and the t-tests can be compared on the same leak

Detection rules (identical to the main analysis)
  1st order / 2nd univariate : as calibrate_sensitivity.py (Welch t, |t| > 4.5
                               in both halves, same sign; 2nd order on the
                               centred-squared traces)
  bivariate                  : each group centred on its own mean, product of
                               the two cycles, Welch t, |t| > 4.5 in both halves
                               with the same sign (run_tvla_second_order.py)
  ADLA                       : Anderson-Darling statistic above the permutation
                               threshold in BOTH halves (adla.detect). The two
                               half thresholds are computed once from the real
                               traces, over the whole trace (max statistic), as
                               in the main analysis.

Resampling: the t-test models resample traces with replacement (bootstrap), as
calibrate_sensitivity.py does. ADLA ranks the values and repeated traces would
create artificial ties, so ADLA trials instead reshuffle each group without
replacement (a new random half-split every trial) and plant a new random leak.

Usage
  python3 glitch_sensitivity.py --npz glitch_traces/X.npz --out glitch_outputs/X/sensitivity
          [--proxies P_tot,P_reg,P_comb] [--cycles 33,75,135] [--trials 200]
          [--ad-trials 100] [--ad-perm 250] [--levels 25] [--seed 1] [--part all|tvla|adla]
  python3 glitch_sensitivity.py --self-test
"""

import argparse
import csv
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "protected", "scripts")))
import calibrate_sensitivity as cal  # noqa: E402  (also puts unprotected/scripts on the path)
import tvla  # noqa: E402
import adla  # noqa: E402

THR = tvla.THRESHOLD
UNIT = "fJ"


def log(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------------
# bivariate
# ---------------------------------------------------------------------
def biv_detect_rows(F1, F2, R1, R2):
    """Bivariate rule on each row-trial. F1, F2: fixed group at the two cycles,
    R1, R2: random group, all (trials, n). Each group centred on its own mean
    (whole group, as run_tvla_second_order.py), then split in halves."""
    def prod(X1, X2):
        return (X1 - X1.mean(1, keepdims=True)) * (X2 - X2.mean(1, keepdims=True))
    YF, YR = prod(F1, F2), prod(R1, R2)
    h, hr = YF.shape[1] // 2, YR.shape[1] // 2
    t1 = cal.welch_rows(YF[:, :h], YR[:, :hr])
    t2 = cal.welch_rows(YF[:, h:], YR[:, hr:])
    return (np.abs(t1) > THR) & (np.abs(t2) > THR) & (np.sign(t1) == np.sign(t2))


def biv_curve(x1, x2, lab, n, levels, trials, seed):
    """x1, x2: neutralised columns of the two cycles. levels: rho = planted
    covariance difference / (sigma1 sigma2). Each cycle gets a leak sized to ITS
    OWN spread, a1 = sqrt(rho) sigma1 and a2 = sqrt(rho) sigma2, so the planted
    covariance difference is a1 a2 = rho sigma1 sigma2 and the leak is equally
    visible in both cycles whatever their spreads (the bivariate analogue of
    measuring a first-order leak as Delta / sigma)."""
    s1, s2 = float(x1.std(ddof=1)), float(x2.std(ddof=1))
    iF, iR = np.flatnonzero(lab == 0), np.flatnonzero(lab == 1)
    hits = np.zeros(len(levels), dtype=int)
    for li, rho in enumerate(levels):
        k = np.sqrt(rho)
        a1, a2 = k * s1, k * s2
        rng = np.random.default_rng([seed, 4242, n, li])
        idF = rng.choice(iF, size=(trials, n), replace=True)
        idR = rng.choice(iR, size=(trials, n), replace=True)
        sF = rng.choice((-1.0, 1.0), size=(trials, n))                 # fixed: same sign at both cycles
        sR1 = rng.choice((-1.0, 1.0), size=(trials, n))                # random: independent signs
        sR2 = rng.choice((-1.0, 1.0), size=(trials, n))
        hits[li] = int(biv_detect_rows(x1[idF] + a1 * sF, x2[idF] + a2 * sF,
                                       x1[idR] + a1 * sR1, x2[idR] + a2 * sR2).sum())
    return hits


def neutralise_pair(P, lab, c1, c2):
    """Both cycles neutralised for second order (equal group means and
    variances), and any REAL covariance between the two cycles removed inside
    each group, so the only bivariate difference left is the planted one
    (same idea as calibrate_sensitivity.neutralise)."""
    x1 = cal.neutralise(P[:, c1], lab, 2)
    x2 = P[:, c2].astype(np.float64).copy()
    for g in (0, 1):
        s = lab == g
        d1 = x1[s] - x1[s].mean()
        v = d1.var()
        if v > 0:
            x2[s] = x2[s] - (np.mean(d1 * (x2[s] - x2[s].mean())) / v) * d1
    return x1, cal.neutralise(x2, lab, 2)


def biv_t_pair(P, lab, c1, c2):
    F, R = P[lab == 0], P[lab == 1]
    yF = (F[:, c1] - F[:, c1].mean()) * (F[:, c2] - F[:, c2].mean())
    yR = (R[:, c1] - R[:, c1].mean()) * (R[:, c2] - R[:, c2].mean())
    t, _ = tvla.welch_t(yF[:, None], yR[:, None])
    return float(t[0])


def theory_biv(rho, n):
    """Expected detection probability of the planted two-cycle leak (each cycle
    +-sqrt(rho) sigma_i) on independent cycles; n traces per group, half-split
    rule (n/2 per group per half). In units of sigma1 sigma2 the product means
    differ by rho; product variances are 1 + 2 rho (fixed) and 1 + 2 rho + rho^2
    (random). Does not depend on how different the two spreads are."""
    rho = np.asarray(rho, dtype=np.float64)
    mu = rho / np.sqrt((2.0 + 4.0 * rho + rho ** 2) / (n / 2.0))
    return cal.phi(mu - THR) ** 2 + cal.phi(-mu - THR) ** 2


def pick_pairs(P, lab, cycles, max_lag=8):
    """For each planting cycle c, the nearest later cycle (lag 1..max_lag) that is
    clean too (|t1|, |t2| < 2, nonzero spread), whose real bivariate |t| with c
    is below 2, and that is NOT a copy of cycle c (correlation below 0.9). In idle
    cycles the energy is the same number every cycle of a trace; such a partner
    adds no information of its own and, once the shared part is removed, has no
    spread left to plant a leak into. Falls back to earlier cycles if no later
    one qualifies."""
    F, R = P[lab == 0], P[lab == 1]
    t1, _ = tvla.welch_t(F, R)
    t2, _ = tvla.welch_t((F - F.mean(0)) ** 2, (R - R.mean(0)) ** 2)
    sd = P.std(0, ddof=1)
    ok = (np.abs(t1) < 2) & (np.abs(t2) < 2) & (sd > 0)
    T = P.shape[1]
    pairs = []
    for c in cycles:
        cands = [c + k for k in range(1, max_lag + 1)] + [c - k for k in range(1, max_lag + 1)]
        for c2 in cands:
            if not (0 <= c2 < T and ok[c2]):
                continue
            r = np.corrcoef(P[:, c], P[:, c2])[0, 1]
            if np.isfinite(r) and abs(r) < 0.9 and abs(biv_t_pair(P, lab, c, c2)) < 2:
                pairs.append((min(c, c2), max(c, c2)))
                break
    return pairs


# ---------------------------------------------------------------------
# ADLA
# ---------------------------------------------------------------------
class AD:
    """ADLA at a fixed half size, with the normalisation of adla.ad_statistic."""

    def __init__(self, nh):
        self.nh = nh
        self.sig = adla.ad_sigma(nh, nh)

    def stat(self, a, b):
        return (adla._ad_raw_1d(a, b) - 1.0) / self.sig


def ad_half_thresholds(P, lab, nperm, seed, alpha):
    """Thresholds of the two halves, exactly as adla.detect computes them on the
    real data (whole trace, max statistic, permutation null, Gumbel tail)."""
    F, R = P[lab == 0], P[lab == 1]
    fh, rh = F.shape[0] // 2, R.shape[0] // 2
    h1 = np.vstack([F[:fh], R[:rh]])
    l1 = np.r_[np.zeros(fh, np.int8), np.ones(rh, np.int8)]
    h2 = np.vstack([F[fh:], R[rh:]])
    l2 = np.r_[np.zeros(F.shape[0] - fh, np.int8), np.ones(R.shape[0] - rh, np.int8)]
    thr1, _ = adla.permutation_threshold(h1, l1, alpha=alpha, n_perm=nperm, seed=seed + 101)
    thr2, _ = adla.permutation_threshold(h2, l2, alpha=alpha, n_perm=nperm, seed=seed + 202)
    return thr1, thr2


def ad_curve(x, lab, model, levels, trials, seed, thr1, thr2, ad, hd_k=None):
    """ADLA detection counts. model 'A' (shift, levels = Delta in fJ) or 'V'
    (variance, levels = a in fJ). Each trial: both groups reshuffled without
    replacement, cut into halves of ad.nh, new random leak planted."""
    iF, iR = np.flatnonzero(lab == 0), np.flatnonzero(lab == 1)
    nh = ad.nh
    hits = np.zeros(len(levels), dtype=int)
    for li, lev in enumerate(levels):
        rng = np.random.default_rng([seed, 777, sum(map(ord, model)), li])
        for _ in range(trials):
            pf, pr = rng.permutation(iF)[:2 * nh], rng.permutation(iR)[:2 * nh]
            F, R = x[pf], x[pr]
            if model == "A":
                F = F + lev
            else:
                F = F + lev * rng.choice((-1.0, 1.0), size=F.shape)
            s1 = ad.stat(F[:nh], R[:nh])
            if s1 <= thr1:
                continue
            s2 = ad.stat(F[nh:], R[nh:])
            hits[li] += int(s2 > thr2)
    return hits


# ---------------------------------------------------------------------
# self test
# ---------------------------------------------------------------------
def self_test():
    log("calibrate_sensitivity.py self-test (first order, second order, spread):")
    cal.self_test()
    rng = np.random.default_rng(3)
    n = 4000
    lab = np.r_[np.zeros(n, int), np.ones(n, int)]
    rng.shuffle(lab)
    x1, x2 = neutralise_pair(np.stack([rng.normal(100, 10, 2 * n), rng.normal(50, 5, 2 * n)], 1), lab, 0, 1)
    s1, s2 = x1.std(ddof=1), x2.std(ddof=1)
    rho0 = np.array([0.0, 0.05, 0.1, 0.15, 0.2])
    h = biv_curve(x1, x2, lab, n, rho0, 300, 1) / 300
    th = theory_biv(rho0, n)
    log("  bivariate vs theory: %s %s" % (np.round(h, 3), np.round(th, 3)))
    assert h[0] < 0.02 and np.all(np.abs(h - th) < 0.1), "bivariate model does not match theory"
    # a bivariate leak must leave the univariate tests blind
    iF, iR = np.flatnonzero(lab == 0), np.flatnonzero(lab == 1)
    sF = rng.choice((-1.0, 1.0), size=iF.size)
    a_top = np.sqrt(rho0[-1]) * s1
    F1 = x1[iF] + a_top * sF
    R1 = x1[iR] + a_top * rng.choice((-1.0, 1.0), size=iR.size)
    tu1 = cal.welch_rows(F1[None], R1[None])[0]
    tu2 = cal.welch_rows(cal.csq_rows(F1[None]), cal.csq_rows(R1[None]))[0]
    log("  bivariate leak seen by univariate tests: t1 %.2f, t2 %.2f (must stay small)" % (tu1, tu2))
    assert abs(tu1) < 4.5 and abs(tu2) < 4.5
    # two cycles with VERY different spreads must give the same curve
    x1u, x2u = neutralise_pair(np.stack([rng.normal(0, 3, 2 * n), rng.normal(0, 0.003, 2 * n)], 1), lab, 0, 1)
    hu = biv_curve(x1u, x2u, lab, n, rho0, 300, 1) / 300
    log("  bivariate, spreads 1000x apart vs theory: %s %s" % (np.round(hu, 3), np.round(th, 3)))
    assert np.all(np.abs(hu - th) < 0.1), "bivariate curve depends on the spread ratio"
    # ADLA: no false alarm without a leak, detection grows with the leak
    nh = 1000
    ad = AD(nh)
    lab2 = np.r_[np.zeros(2 * nh, int), np.ones(2 * nh, int)]
    x = cal.neutralise(rng.normal(0, 1, 4 * nh), lab2, 2)
    hA = ad_curve(x, lab2, "A", np.array([0.0, 0.1, 0.3]), 60, 1, 6.0, 6.0, ad) / 60
    log("  ADLA shift model (0, 0.1, 0.3 sigma): %s" % np.round(hA, 3))
    assert hA[0] < 0.05 and hA[2] > 0.9 and hA[2] >= hA[1], "ADLA shift model misbehaves"
    log("[SELF-TEST] PASS")


# ---------------------------------------------------------------------
# plots (one trace count only: all traces of the run)
# ---------------------------------------------------------------------
def plots(out, tag, res, meta):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = meta["n"]
    ntot = meta["n_total"]
    lbl = "%d traces (%d fixed + %d random)" % (ntot, n, n)

    def eb(ax, x, r, **kw):
        return ax.errorbar(x, r["p"], yerr=[r["p"] - r["lo"], r["hi"] - r["p"]],
                           marker="o", ms=3, lw=1.2, capsize=2, **kw)

    def deco(ax, xlabel, title, ylabel="detection probability"):
        ax.axhline(0.95, color="k", lw=0.6, ls=":")
        ax.axhline(0.05, color="k", lw=0.6, ls=":")
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=10)
        ax.set_ylim(-0.03, 1.03)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)

    def save(fig, proxy, name, sup):
        fig.suptitle("%s  %s: %s\n%s" % (tag, proxy, sup, lbl), fontsize=11)
        fig.tight_layout()
        fig.savefig(os.path.join(out, "%s__%s__sensitivity_%s.png" % (tag, proxy, name)), dpi=150)
        plt.close(fig)

    adla_plot = _adla_plot_factory(res, plt, eb, deco, save)
    for proxy in meta["proxies"]:
        cyc = meta["cycles"][proxy]
        if not cyc:
            continue

        if not meta["tvla"]:
            adla_plot(proxy, cyc)
            continue

        # 1) first order, mean shift
        fig, axes = plt.subplots(1, len(cyc), figsize=(5 * len(cyc), 4.4), squeeze=False)
        for ax, c in zip(axes[0], cyc):
            r = res.get((proxy, c, "A"))
            if r is None:
                continue
            ln = eb(ax, r["dsig"], r, label="simulated")
            ax.plot(r["dsig"], cal.theory_first(r["dsig"], n), ls="--", lw=0.9,
                    color=ln[0].get_color(), label="theory")
            deco(ax, "planted group-mean difference  Delta / sigma",
                 "cycle %d  (sigma = %.1f %s)" % (c, r["sigma"], UNIT))
        save(fig, proxy, "shift", "first-order TVLA, mean-shift leak")

        # 2) first order, shift vs Hamming-distance model
        fig, ax = plt.subplots(figsize=(7, 4.6))
        for c in cyc:
            for m, ls, nm in (("A", "-", "mean shift"), ("B", "--", "Hamming-distance leak")):
                r = res.get((proxy, c, m))
                if r is not None:
                    ax.plot(r["dsig"], r["p"], ls=ls, marker="o", ms=3, label="cycle %d, %s" % (c, nm))
        deco(ax, "planted group-mean difference  Delta / sigma", "first-order TVLA, two leak models")
        save(fig, proxy, "models", "first-order TVLA, leak models")

        # 3) pitfall
        c = cyc[0]
        if (proxy, c, "P") in res:
            fig, ax = plt.subplots(figsize=(7, 4.6))
            for m, nm in (("P6", "fixed group flips 6 bits"), ("P", "fixed group flips 4 bits (= random mean)")):
                r = res[(proxy, c, m)]
                ax.plot(r["lev"], r["p"], marker="o", ms=3, label=nm)
            deco(ax, "raw scale factor k  (%s per flipped bit)" % UNIT,
                 "cycle %d: the x-axis must be Delta, not a raw scale factor" % c)
            save(fig, proxy, "pitfall", "first-order TVLA, scale-factor pitfall")

        # 4) second order, univariate (variance leak)
        fig, axes = plt.subplots(1, len(cyc), figsize=(5 * len(cyc), 4.4), squeeze=False)
        for ax, c in zip(axes[0], cyc):
            r = res.get((proxy, c, "V"))
            if r is None:
                continue
            eb(ax, r["vsig"], r, label="simulated")
            deco(ax, "planted variance difference  a^2 / sigma^2", "cycle %d" % c)
        save(fig, proxy, "2nd_order", "second-order univariate TVLA, variance leak (equal means)")

        # 5) spread over m cycles
        fig, axes = plt.subplots(1, len(cyc), figsize=(5 * len(cyc), 4.4), squeeze=False)
        for ax, c in zip(axes[0], cyc):
            for mm in meta["spread"]:
                r = res.get((proxy, c, "S%d" % mm))
                if r is None:
                    continue
                ln = eb(ax, r["dsig"], r, label="m=%d cycles (%d..%d)" % (mm, c, c + mm - 1))
                ax.plot(r["dsig"], cal.theory_spread(r["dsig"], mm, n), ls="--", lw=0.9,
                        color=ln[0].get_color())
            deco(ax, "TOTAL leak over the m cycles  (sum of Delta/sigma)", "starting at cycle %d" % c,
                 ylabel="detection probability (any of the m cycles)")
        save(fig, proxy, "spread", "first-order TVLA, leak spread over m neighbouring cycles (dashed = theory)")

        # 6) bivariate
        pairs = meta["pairs"].get(proxy, [])
        if pairs:
            fig, axes = plt.subplots(1, len(pairs), figsize=(5 * len(pairs), 4.4), squeeze=False)
            for ax, pr in zip(axes[0], pairs):
                r = res.get((proxy, pr, "biv"))
                if r is None:
                    continue
                ln = eb(ax, r["rho"], r, label="simulated")
                ax.plot(r["rho"], theory_biv(r["rho"], n), ls="--", lw=0.9, color=ln[0].get_color(),
                        label="theory")
                deco(ax, "planted covariance difference / (sigma1 sigma2)",
                     "cycles %d and %d" % pr)
            save(fig, proxy, "bivariate", "second-order bivariate TVLA, two-cycle leak "
                                          "(each cycle alone unchanged)")

        if meta["adla"]:
            adla_plot(proxy, cyc)


def _adla_plot_factory(res, plt, eb, deco, save):
    """the ADLA figure (needs the t-test curves A and V for the dashed comparison)"""
    def adla_plot(proxy, cyc):
        fig, axes = plt.subplots(2, len(cyc), figsize=(5 * len(cyc), 8), squeeze=False)
        for j, c in enumerate(cyc):
            for i, (m, xk, xl, tname) in enumerate(
                    (("A", "dsig", "planted group-mean difference  Delta / sigma", "1st-order TVLA"),
                     ("V", "vsig", "planted variance difference  a^2 / sigma^2", "2nd-order TVLA"))):
                ax = axes[i][j]
                r = res.get((proxy, c, "AD" + m))
                if r is None:
                    continue
                eb(ax, r[xk], r, label="ADLA", color="darkorange")
                rt = res.get((proxy, c, m))
                if rt is not None:
                    ax.plot(rt[xk], rt["p"], ls="--", lw=1.0, color="gray", label=tname)
                deco(ax, xl, "cycle %d, %s leak" % (c, "mean-shift" if m == "A" else "variance"))
        save(fig, proxy, "adla", "ADLA on the same planted leaks (dashed = t-test)")
    return adla_plot


# ---------------------------------------------------------------------
def summarise(summ, key, x95, size95, mean_act, fpr, **extra):
    d = {"x95": x95, "size95": size95, "mean_act": mean_act, "fpr": fpr}
    d.update(key)
    d.update(extra)
    summ.append(d)


def pct(x):
    return "%.1f %%" % (100 * x) if np.isfinite(x) else "not reached"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--npz")
    ap.add_argument("--out")
    ap.add_argument("--cycles", default="", help="comma list; default = auto (one clean cycle per third)")
    ap.add_argument("--proxies", default="P_tot,P_reg,P_comb")
    ap.add_argument("--trials", type=int, default=200, help="trials per point, t-test models")
    ap.add_argument("--ad-trials", type=int, default=100, help="trials per point, ADLA (slower)")
    ap.add_argument("--ad-perm", type=int, default=250,
                    help="label permutations for each ADLA half threshold (main analysis: PERM/2 = 250)")
    ap.add_argument("--alpha", type=float, default=adla.DEFAULT_ALPHA)
    ap.add_argument("--part", choices=("all", "tvla", "adla"), default="all",
                    help="tvla = 1st order, 2nd univariate, bivariate only (fast); adla = ADLA only (slow)")
    ap.add_argument("--no-adla", action="store_true", help="same as --part tvla")
    ap.add_argument("--levels", type=int, default=25)
    ap.add_argument("--nperm", type=int, default=200, help="label permutations for trace-wide false alarm")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--spread", default="1,2,4,8")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    if a.self_test:
        self_test()
        return
    if not a.npz or not a.out:
        ap.error("--npz and --out are required")

    part = "tvla" if a.no_adla else a.part
    do_tvla, do_adla = part in ("all", "tvla"), part in ("all", "adla")
    sfx = "" if part == "all" else "_" + part
    t0 = time.time()
    d = np.load(a.npz, allow_pickle=True)
    lab = d["labels"].astype(int)
    nF, nR = int((lab == 0).sum()), int((lab == 1).sum())
    n = min(nF, nR)
    proxies = [p.strip() for p in a.proxies.split(",") if p.strip() and p.strip() in d.files]
    tag = os.path.basename(a.npz).replace(".npz", "")
    os.makedirs(a.out, exist_ok=True)
    spread = [int(v) for v in a.spread.split(",") if v.strip()]
    pm = str(d["power_model"]) if "power_model" in d.files else "gate-level, glitches included"

    log("=" * 78)
    log("SENSITIVITY CALIBRATION (glitch traces)  %s   part: %s"
        % (tag, {"all": "TVLA + ADLA", "tvla": "TVLA (1st order, 2nd univariate, 2nd bivariate)",
                 "adla": "ADLA"}[part]))
    log("  power model: %s" % pm)
    log("  traces: %d fixed, %d random; evaluated at all of them (%d per group)" % (nF, nR, n))
    log("  threshold |t| > %.1f with half-split confirmation; ADLA alpha %g" % (THR, a.alpha))
    log("  trials per point: %d (t-tests), %d (ADLA); seed %d" % (a.trials, a.ad_trials, a.seed))

    res = {}
    meta = {"proxies": proxies, "n": n, "n_total": nF + nR, "cycles": {}, "pairs": {},
            "spread": spread, "adla": do_adla, "tvla": do_tvla, "fpr": {}}
    rows, summ = [], []

    def add_rows(proxy, cyc_s, test, model, lev, x, h, trials, p, lo, hi, th=None):
        for i in range(len(lev)):
            rows.append([proxy, cyc_s, test, model, n, "%.6g" % lev[i], "%.6g" % x[i], h[i], trials,
                         "%.4f" % p[i], "%.4f" % lo[i], "%.4f" % hi[i],
                         "" if th is None else "%.4f" % th[i]])

    for proxy in proxies:
        P = d[proxy].astype(np.float64)
        cyc = [int(c) for c in a.cycles.split(",") if c.strip()] if a.cycles else cal.pick_cycles(P, lab)
        meta["cycles"][proxy] = cyc
        F, R = P[lab == 0], P[lab == 1]
        t1_real, _ = tvla.welch_t(F, R)
        t2_real, _ = tvla.welch_t((F - F.mean(0)) ** 2, (R - R.mean(0)) ** 2)
        log("-" * 78)
        log("%s: planting cycles %s" % (proxy, cyc))
        if not cyc:
            log("  no clean cycle found, skipped")
            continue

        dmax = (THR + 3.0) / np.sqrt(n / 4.0) * 1.25
        dsig = np.linspace(0, dmax, a.levels)

        for c in cyc:
            x1 = cal.neutralise(P[:, c], lab, 1)
            x2 = cal.neutralise(P[:, c], lab, 2)
            sig = float(x1.std(ddof=1))
            mean_act = float(P[:, c].mean())
            log("  cycle %d: sigma %.2f %s, mean energy %.1f %s, real t1 %.2f t2 %.2f"
                % (c, sig, UNIT, mean_act, UNIT, t1_real[c], t2_real[c]))
            if sig <= 0:
                log("    skipped: no spread at this cycle")
                continue
            xc = x2 - x2.mean()
            s4 = float(np.mean(xc ** 4) - np.mean(xc ** 2) ** 2)
            vsig = np.linspace(0, (THR + 3.0) * np.sqrt(2 * s4 / (n / 2.0)) / sig ** 2 * 1.3, a.levels)

            for m in (("A", "B", "V") if do_tvla else ("A", "V")):
                if m == "V":
                    lev = np.sqrt(vsig) * sig
                    h = cal.curve(x2, lab, m, n, lev, a.trials, a.seed, 0.0)
                    xs = vsig
                else:
                    lev = dsig * sig
                    h = cal.curve(x1, lab, m, n, lev, a.trials, a.seed, 0.0)
                    xs = dsig
                p = h / a.trials
                lo, hi = cal.wilson(h, a.trials)
                res[(proxy, c, m)] = {"lev": lev, "dsig": dsig, "vsig": vsig, "p": p, "lo": lo, "hi": hi,
                                      "sigma": sig}
                if not do_tvla:
                    continue
                test = "2nd-order univariate" if m == "V" else "1st-order"
                add_rows(proxy, c, test, cal.mname(m), lev, xs, h, a.trials, p, lo, hi,
                         cal.theory_first(dsig, n) if m == "A" else None)
                x95 = cal.delta95(xs, p)
                summarise(summ, {"proxy": proxy, "cycle": str(c), "test": test, "model": cal.mname(m)},
                          x95, x95 * sig ** 2 if m == "V" else x95 * sig, mean_act, p[0], sigma=sig)

            if not do_tvla:
                continue
            if c == cyc[0]:
                k6 = (dsig * sig) / (cal.HD_FIX - cal.HD_RAND_MEAN)
                for m in ("P", "P6"):
                    h = cal.curve(x1, lab, m, n, k6, a.trials, a.seed, 0.0)
                    p = h / a.trials
                    lo, hi = cal.wilson(h, a.trials)
                    res[(proxy, c, m)] = {"lev": k6, "dsig": dsig, "p": p, "lo": lo, "hi": hi, "sigma": sig}

            T = P.shape[1]
            tots = np.linspace(0, dmax * max(spread), 2 * a.levels)
            for mm in spread:
                if c + mm > T:
                    continue
                cols = list(range(c, c + mm))
                X = np.stack([cal.neutralise(P[:, j], lab, 1) for j in cols], 1)
                sigs = X.std(0, ddof=1)
                if np.any(sigs <= 0):
                    log("    spread m=%d skipped: a cycle in %s has no spread" % (mm, cols))
                    continue
                h = cal.curve_spread(X, lab, n, tots, a.trials, a.seed, 0.0, sigs)
                p = h / a.trials
                lo, hi = cal.wilson(h, a.trials)
                res[(proxy, c, "S%d" % mm)] = {"lev": tots, "dsig": tots, "p": p, "lo": lo, "hi": hi,
                                               "sigma": sig}
                add_rows(proxy, c, "1st-order", "spread m=%d" % mm, (tots / mm) * sigs.sum(), tots, h,
                         a.trials, p, lo, hi, cal.theory_spread(tots, mm, n))
                x95 = cal.delta95(tots, p)
                summarise(summ, {"proxy": proxy, "cycle": "%d-%d" % (c, c + mm - 1), "test": "1st-order",
                                 "model": "spread m=%d" % mm},
                          x95, (x95 / mm) * float(sigs.sum()), float(P[:, cols].mean(0).sum()), p[0],
                          sigma=sig)
            log("    1st order and univariate 2nd order done  (%.0f s)" % (time.time() - t0))

        # bivariate
        pairs = pick_pairs(P, lab, cyc) if do_tvla else []
        meta["pairs"][proxy] = pairs
        rho_max = (THR + 3.0) * np.sqrt(2.0 / (n / 2.0)) * 1.3
        rho = np.linspace(0, rho_max, a.levels)
        for pr in pairs:
            c1, c2 = pr
            x1, x2 = neutralise_pair(P, lab, c1, c2)
            s1, s2 = float(x1.std(ddof=1)), float(x2.std(ddof=1))
            if s1 <= 0 or s2 <= 1e-6 * s1:
                log("  pair %d-%d skipped: the second cycle has no spread of its own" % pr)
                continue
            lev = rho * s1 * s2                        # planted covariance difference, fJ^2
            h = biv_curve(x1, x2, lab, n, rho, a.trials, a.seed)
            p = h / a.trials
            lo, hi = cal.wilson(h, a.trials)
            res[(proxy, pr, "biv")] = {"lev": lev, "rho": rho, "p": p, "lo": lo, "hi": hi}
            add_rows(proxy, "%d-%d" % pr, "2nd-order bivariate", "biv", lev, rho, h, a.trials, p, lo, hi,
                     theory_biv(rho, n))
            x95 = cal.delta95(rho, p)
            summarise(summ, {"proxy": proxy, "cycle": "%d-%d" % pr, "test": "2nd-order bivariate",
                             "model": "biv"}, x95, x95 * s1 * s2,
                      float(P[:, c1].mean() + P[:, c2].mean()), p[0], sigma=float(np.sqrt(s1 * s2)))
            log("  pair %d-%d: sigma %.3g / %.3g %s, real bivariate t %.2f"
                % (c1, c2, s1, s2, UNIT, biv_t_pair(P, lab, c1, c2)))
        if do_tvla:
            log("    bivariate done  (%.0f s)" % (time.time() - t0))

        # ADLA
        if do_adla:
            log("  ADLA: half thresholds from %d label permutations per half (takes a while) ..." % a.ad_perm)
            thr1, thr2 = ad_half_thresholds(P, lab, a.ad_perm, a.seed, a.alpha)
            nh = min(nF, nR) // 2
            ad = AD(nh)
            log("    half thresholds %.2f / %.2f  (%.0f s)" % (thr1, thr2, time.time() - t0))
            meta.setdefault("ad_thr", {})[proxy] = (thr1, thr2)
            for c in cyc:
                if (proxy, c, "A") not in res:
                    continue
                r0 = res[(proxy, c, "A")]
                sig = r0["sigma"]
                ds_ad = np.linspace(0, dmax * 1.6, a.levels)
                vs_ad = res[(proxy, c, "V")]["vsig"] * 1.6
                for m, xs in (("A", ds_ad), ("V", vs_ad)):
                    x = cal.neutralise(P[:, c], lab, 1 if m == "A" else 2)
                    lev = xs * sig if m == "A" else np.sqrt(xs) * sig
                    h = ad_curve(x, lab, m, lev, a.ad_trials, a.seed, thr1, thr2, ad)
                    p = h / a.ad_trials
                    lo, hi = cal.wilson(h, a.ad_trials)
                    res[(proxy, c, "AD" + m)] = {"lev": lev, "dsig": xs, "vsig": xs, "p": p, "lo": lo, "hi": hi,
                                                 "sigma": sig}
                    add_rows(proxy, c, "ADLA", cal.mname(m), lev, xs, h, a.ad_trials, p, lo, hi)
                    x95 = cal.delta95(xs, p)
                    summarise(summ, {"proxy": proxy, "cycle": str(c), "test": "ADLA", "model": cal.mname(m)},
                              x95, x95 * sig ** 2 if m == "V" else x95 * sig, float(P[:, c].mean()), p[0],
                              sigma=sig)
                log("    ADLA cycle %d done  (%.0f s)" % (c, time.time() - t0))

        if do_tvla:
            fa1 = cal.tracewide_fpr(P, lab, a.nperm, a.seed, 1)
            fa2 = cal.tracewide_fpr(P, lab, a.nperm, a.seed, 2)
            meta["fpr"][proxy] = (fa1, fa2)

        # plain-English summary for this proxy
        log("")
        log("  %s, %d traces: smallest leak caught 95 %% of the time" % (proxy, nF + nR))
        for s in summ:
            if s["proxy"] != proxy:
                continue
            if s["model"] == "var":
                log("    %-21s cycle %-7s variance leak : a^2 = %s of sigma^2  (false alarm at 0: %.3f)"
                    % (s["test"], s["cycle"], pct(s["x95"]), s["fpr"]))
            elif s["model"] == "biv":
                log("    %-21s cycles %-6s two-cycle leak: covariance = %s of sigma1*sigma2  (false alarm at 0: %.3f)"
                    % (s["test"], s["cycle"], pct(s["x95"]), s["fpr"]))
            elif s["model"].startswith("spread"):
                log("    %-21s cycles %-6s %s : total %s of sigma  (false alarm at 0: %.3f)"
                    % (s["test"], s["cycle"], s["model"], pct(s["x95"]), s["fpr"]))
            else:
                log("    %-21s cycle %-7s %-5s : Delta = %s of sigma = %.3f %s = %.3f %% of the mean energy"
                    "  (false alarm at 0: %.3f)"
                    % (s["test"], s["cycle"], s["model"], pct(s["x95"]), s["size95"], UNIT,
                       100 * s["size95"] / s["mean_act"] if s["mean_act"] else float("nan"), s["fpr"]))
        if do_tvla:
            log("  trace-wide false alarm (permuted labels, any cycle): first order %d/%d, second order %d/%d"
                % (fa1, a.nperm, fa2, a.nperm))

    with open(os.path.join(a.out, "%s__sensitivity%s_curves.csv" % (tag, sfx)), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["proxy", "cycle", "test", "model", "traces_per_group",
                    "planted (Delta fJ; a fJ for var and ADLA var; covariance fJ^2 for biv; total fJ for spread)",
                    "x_axis (Delta/sigma; a^2/sigma^2 for var; a^2/(sigma1 sigma2) for biv; "
                    "total Delta/sigma for spread)",
                    "detected", "trials", "p_detect", "ci95_low", "ci95_high", "theory"])
        w.writerows(rows)
    with open(os.path.join(a.out, "%s__sensitivity%s_summary.csv" % (tag, sfx)), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["proxy", "cycle", "test", "model", "traces_per_group", "sigma_fJ", "mean_energy_fJ",
                    "x95 (Delta/sigma; a^2/sigma^2 for var; a^2/(sigma1 sigma2) for biv; total for spread)",
                    "size95 (Delta fJ; a^2 fJ^2 for var; covariance fJ^2 for biv; total fJ for spread)",
                    "false_alarm_at_0", "tracewide_fa_1st", "tracewide_fa_2nd", "nperm"])
        for s in summ:
            fa1, fa2 = meta["fpr"].get(s["proxy"], ("", ""))
            w.writerow([s["proxy"], s["cycle"], s["test"], s["model"], n, "%.4f" % s["sigma"],
                        "%.2f" % s["mean_act"], "%.5f" % s["x95"], "%.5g" % s["size95"],
                        "%.4f" % s["fpr"], fa1, fa2, a.nperm])
    try:
        plots(a.out, tag, res, meta)
    except ImportError:
        log("[plot] matplotlib not available, plots skipped")
    log("-" * 78)
    log("written to %s  (%.0f s)" % (a.out, time.time() - t0))
    log("=" * 78)


if __name__ == "__main__":
    main()