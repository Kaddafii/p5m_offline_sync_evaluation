#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Statistical Analysis for Offline-First Server-Win Synchronization Evaluation (Round-2)
Manuscript ID: JACOST-1683

Outputs complete console + text report covering:
  1. Per-condition correctness (95% Wilson score CI), duration (Mean±SD, Median/IQR),
     strict network retries (Mean±SD, Median/IQR), failed HTTP attempts,
     application dependency retries (S3), and client delivery verification (I9/I10).
  2. Per-scenario pass rates across all 11 scenarios (S0-S10) and S10 payload isolation audit.
  3. Parametric assumption tests: Shapiro-Wilk normality & median-centered Levene test.
  4. Non-parametric omnibus Kruskal-Wallis H + epsilon-squared effect size, followed by
     Bonferroni-corrected Mann-Whitney U post-hoc tests and Cliff's delta.
  5. Partial domain-logic ablation baseline comparison (30 runs x 11 scenarios = 330 runs).
"""

import itertools
import os
import sys
import numpy as np
import pandas as pd
from scipy import stats

ORDER = [
    "Normal",
    "High latency",
    "Packet loss",
    "Connection reset",
    "Repeated disconnection",
]
SCENARIOS = [f"S{i}" for i in range(11)]
INV = {
    "S0": "I1,I9,I11",
    "S1": "I2",
    "S2": "I3",
    "S3": "I1,I9",
    "S4": "I6",
    "S5": "I5",
    "S6": "I4",
    "S7": "I7",
    "S8": "I11",
    "S9": "I8",
    "S10": "I10",
}


def epsilon_squared(H, k, n):
    return (H - k + 1) / (n - k)


def cliffs_delta(a, b):
    a = np.asarray(a)
    b = np.asarray(b)
    gt = sum(np.sum(x > b) for x in a)
    lt = sum(np.sum(x < b) for x in a)
    return (gt - lt) / (len(a) * len(b))


def cliffs_magnitude(d):
    ad = abs(d)
    if ad < 0.147:
        return "negligible"
    if ad < 0.33:
        return "small"
    if ad < 0.474:
        return "medium"
    return "large"


def wilson_ci(success, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = success / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half) * 100, min(1.0, center + half) * 100)


def run_analysis(results_csv, baseline_csv=None, report_out=None):
    lines = []
    def out(s=""):
        print(s)
        lines.append(s)

    df = pd.read_csv(results_csv)
    df = df[df["violation_count"] >= 0].copy()
    present_conds = [c for c in ORDER if c in df["condition"].unique()]
    n, k = len(df), len(present_conds)

    out("=" * 92)
    out(f"1. SUMMARY BY NETWORK CONDITION (source: {os.path.basename(results_csv)}, n={n}, k={k})")
    out("=" * 92)
    out(
        f"{'Condition':24s} {'Pass [95% Wilson CI]':>24s} {'Dur Mean±SD':>15s} "
        f"{'Dur Med(IQR)':>15s} {'NetRetry M±SD':>14s} {'NetRetry Med(IQR)':>18s} {'Req':>6s}"
    )
    for cond in present_conds:
        s = df[df["condition"] == cond]
        su, tot = int(s["passed"].sum()), len(s)
        lo, hi = wilson_ci(su, tot)
        d_mean, d_sd = s["duration_ms"].mean(), s["duration_ms"].std(ddof=1)
        d_med = s["duration_ms"].median()
        d_iqr = s["duration_ms"].quantile(0.75) - s["duration_ms"].quantile(0.25)
        r_mean, r_sd = s["network_retry"].mean(), s["network_retry"].std(ddof=1)
        r_med = s["network_retry"].median()
        r_iqr = s["network_retry"].quantile(0.75) - s["network_retry"].quantile(0.25)
        req_m = s["request_api"].mean()
        out(
            f"{cond:24s} {f'{su}/{tot} [{lo:.1f},{hi:.1f}]':>24s} "
            f"{f'{d_mean:.0f}±{d_sd:.0f}':>15s} {f'{d_med:.0f}({d_iqr:.0f})':>15s} "
            f"{f'{r_mean:.2f}±{r_sd:.2f}':>14s} {f'{r_med:.1f}({r_iqr:.1f})':>18s} {req_m:6.2f}"
        )

    su_all, tot_all = int(df["passed"].sum()), len(df)
    lo_all, hi_all = wilson_ci(su_all, tot_all)
    out(f"\nOVERALL CORRECTNESS: {su_all}/{tot_all} = {su_all/tot_all*100:.2f}% (95% Wilson CI [{lo_all:.2f}%, {hi_all:.2f}%])")

    out("\n--- Separate Retry Breakdown (Network Retries vs Failed Attempts vs S3 Dependency Retry) ---")
    for cond in present_conds:
        s = df[df["condition"] == cond]
        s_s3 = s[s["scenario"] == "S3"]
        out(
            f"  {cond:24s}: network_retry={s['network_retry'].mean():.2f}±{s['network_retry'].std(ddof=1):.2f} "
            f"(vals={sorted(s['network_retry'].unique().tolist())}) | "
            f"failed_attempts={s['failed_attempts'].mean():.2f}±{s['failed_attempts'].std(ddof=1):.2f} "
            f"(vals={sorted(s['failed_attempts'].unique().tolist())}) | "
            f"S3 dependency_retry={s_s3['dependency_retry'].mean():.2f}"
        )

    out("\n" + "=" * 92)
    out("2. PASS RATE BY SCENARIO & S10 PAYLOAD ISOLATION CHECK")
    out("=" * 92)
    for sc in SCENARIOS:
        s = df[df["scenario"] == sc]
        if s.empty:
            continue
        su, tot = int(s["passed"].sum()), len(s)
        out(f"  {sc:4s} ({INV[sc]:10s}): {su:4d}/{tot:<4d} = {su/tot*100:6.2f}%")

    failed_rows = df[df["passed"] == 0]
    if not failed_rows.empty:
        out(f"\n  Failed runs ({len(failed_rows)}):")
        out(failed_rows[["condition", "scenario", "run", "violation_count"]].to_string(index=False))
    else:
        out("\n  Zero invariant violations across all executed cells.")

    s10 = df[df["scenario"] == "S10"]
    if not s10.empty:
        out("\n--- S10 Payload Isolation Across Conditions (KB = bytes / 1024) ---")
        for cond in present_conds:
            g = s10[s10["condition"] == cond]
            if g.empty:
                continue
            kb = g["payload_bytes"] / 1024.0
            out(
                f"  {cond:24s}: dur={g['duration_ms'].mean():7.1f}±{g['duration_ms'].std(ddof=1):6.1f} ms | "
                f"payload={kb.mean():6.1f} KB (min={kb.min():6.1f}, max={kb.max():6.1f} KB) | "
                f"in_band={int(g['in_band_delivered'].sum())}/{len(g)} | post_rec={int(g['post_recovery_delivered'].sum())}/{len(g)}"
            )

    if len(present_conds) >= 2:
        out("\n" + "=" * 92)
        out("3. ASSUMPTION CHECKS (Shapiro-Wilk Normality & Median-Centered Levene)")
        out("=" * 92)
        groups_dur = [df[df["condition"] == c]["duration_ms"].values for c in present_conds]
        for cond in present_conds:
            vals = df[df["condition"] == cond]["duration_ms"].values
            if len(vals) >= 3:
                W, p = stats.shapiro(vals)
                out(f"  Shapiro-Wilk {cond:24s}: W={W:.4f}, p={p:.2e}")
        Lv, pv = stats.levene(*groups_dur, center="median")
        out(f"  Levene (median-centered)     : W={Lv:.2f}, p={pv:.2e}")

        out("\n" + "=" * 92)
        out("4. KRUSKAL-WALLIS OMNIBUS & BONFERRONI MANN-WHITNEY POST-HOC")
        out("=" * 92)
        for col, label in [("duration_ms", "Duration (ms)"), ("network_retry", "Strict Network Retries")]:
            g = [df[df["condition"] == c][col].values for c in present_conds]
            H, p = stats.kruskal(*g)
            eps2 = epsilon_squared(H, len(g), n)
            out(f"\n  [{label}] H({len(g)-1}) = {H:.2f}, p = {p:.2e}, epsilon^2 = {eps2:.4f}")
            pairs = list(itertools.combinations(present_conds, 2))
            m_pairs = len(pairs)
            for a, b in pairs:
                A = df[df["condition"] == a][col].values
                B = df[df["condition"] == b][col].values
                try:
                    _, p_mw = stats.mannwhitneyu(A, B, alternative="two-sided")
                except ValueError:
                    p_mw = 1.0
                p_adj = min(p_mw * m_pairs, 1.0)
                d = cliffs_delta(A, B)
                mag = cliffs_magnitude(d)
                out(f"    {a:22s} vs {b:22s}: p_adj={p_adj:.2e}, delta={d:+.2f} ({mag})")

    if baseline_csv and os.path.exists(baseline_csv):
        out("\n" + "=" * 92)
        out("5. PARTIAL DOMAIN-LOGIC ABLATION BASELINE COMPARISON (Normal Condition)")
        out("=" * 92)
        b = pd.read_csv(baseline_csv)
        b = b[b["violation_count"] >= 0]
        norm_df = df[df["condition"] == "Normal"]
        out(f"  {'Scenario':10s} {'Invariants':12s} {'Server-Win (Normal)':22s} {'Ablation Baseline':20s}")
        failed_sc = []
        for sc in SCENARIOS:
            bs = b[b["scenario"] == sc]
            ms = norm_df[norm_df["scenario"] == sc]
            if bs.empty:
                continue
            b_pass = f"{int(bs['passed'].sum())}/{len(bs)}"
            m_pass = f"{int(ms['passed'].sum())}/{len(ms)}" if not ms.empty else "N/A"
            if bs["passed"].mean() < 1.0:
                failed_sc.append(sc)
            out(f"  {sc:10s} {INV[sc]:12s} {m_pass:22s} {b_pass:20s}")
        out(f"\n  Ablation baseline failed exactly on: {', '.join(failed_sc) if failed_sc else 'none'}")

    if report_out:
        os.makedirs(os.path.dirname(os.path.abspath(report_out)), exist_ok=True)
        with open(report_out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"\nSaved statistical report to: {report_out}")


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res_csv = sys.argv[1] if len(sys.argv) > 1 else os.path.join(base_dir, "data", "results.csv")
    base_csv = sys.argv[2] if len(sys.argv) > 2 else os.path.join(base_dir, "data", "results_baseline_lww.csv")
    rep_txt = os.path.join(base_dir, "data", "statistical_report_round2.txt")
    run_analysis(res_csv, base_csv, rep_txt)
