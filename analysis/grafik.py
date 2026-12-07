#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Publication Figure Generator for JACOST-1683 (Round-2)
Generates:
  1. Figure_4_heatmap_condition_scenario.png (5 x 11 condition-by-scenario duration & pass-rate matrix)
  2. Figure_5_duration_overhead.png          (Mean ± SD duration per network condition)
  3. Figure_6_network_retries.png            (Mean ± SD strict network retries per condition, separated from S3 deferral)
  4. bukti_ringkasan_eksekusi_dan_synclog.png (Visual verification dashboard of CSV + SyncLog commit evidence)
"""

import glob
import os
import sys
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
import matplotlib.font_manager as _fm

_avail = {f.name for f in _fm.fontManager.ttflist}
plt.rcParams["font.family"] = "Times New Roman" if "Times New Roman" in _avail else "DejaVu Serif"

CONDITION_ORDER = [
    "Normal",
    "High latency",
    "Packet loss",
    "Connection reset",
    "Repeated disconnection",
]
SCENARIO_ORDER = [f"S{i}" for i in range(11)]


def generate_figures(results_csv, out_dir, data_dir=None):
    os.makedirs(out_dir, exist_ok=True)
    df = pd.read_csv(results_csv)
    df = df[df["violation_count"] >= 0].copy()
    present_conds = [c for c in CONDITION_ORDER if c in df["condition"].unique()]

    # 1. Figure 4: 5 x 11 Heatmap (LogNorm duration + [passed/N] annotation)
    mean_mat = np.zeros((len(present_conds), len(SCENARIO_ORDER)))
    sd_mat = np.zeros_like(mean_mat)
    pass_mat = np.zeros_like(mean_mat, dtype=int)
    tot_mat = np.zeros_like(mean_mat, dtype=int)

    for i, cond in enumerate(present_conds):
        for j, scn in enumerate(SCENARIO_ORDER):
            cell = df[(df["condition"] == cond) & (df["scenario"] == scn)]
            if not cell.empty:
                mean_mat[i, j] = cell["duration_ms"].mean()
                sd_mat[i, j] = cell["duration_ms"].std(ddof=1)
                pass_mat[i, j] = int(cell["passed"].sum())
                tot_mat[i, j] = len(cell)

    fig, ax = plt.subplots(figsize=(13.2, 5.2))
    vmin = max(100.0, float(np.nanmin(mean_mat[mean_mat > 0])))
    vmax = max(vmin * 2, float(np.nanmax(mean_mat)))
    im = ax.imshow(mean_mat, cmap="YlOrRd", norm=LogNorm(vmin=vmin, vmax=vmax), aspect="auto")

    ax.set_xticks(range(len(SCENARIO_ORDER)))
    ax.set_xticklabels(SCENARIO_ORDER, fontsize=10.5, fontweight="bold")
    ax.set_yticks(range(len(present_conds)))
    ax.set_yticklabels(present_conds, fontsize=10.5, fontweight="bold")
    ax.set_xlabel("Conflict / Consistency Scenario", fontsize=11, labelpad=6)
    ax.set_ylabel("Injected Network Condition", fontsize=11, labelpad=6)
    ax.set_title(
        "Synchronization Duration (ms, Mean ± SD) and Invariant Pass Count [Passed/30] Across Condition × Scenario Matrix",
        fontsize=11.5, fontweight="bold", pad=10,
    )

    log_mid = np.sqrt(vmin * vmax)
    for i in range(len(present_conds)):
        for j in range(len(SCENARIO_ORDER)):
            val = mean_mat[i, j]
            sd = sd_mat[i, j]
            p_cnt = pass_mat[i, j]
            t_cnt = tot_mat[i, j]
            txt_color = "white" if val > log_mid * 1.35 else "#1E293B"
            txt = f"{val:.0f}±{sd:.0f}\n[{p_cnt}/{t_cnt}]"
            ax.text(j, i, txt, ha="center", va="center", fontsize=8.3, color=txt_color, fontweight="bold")

    cbar = fig.colorbar(im, ax=ax, pad=0.02)
    cbar.set_label("Mean Duration (ms, log scale)", fontsize=10)
    fig.tight_layout()
    f4_path = os.path.join(out_dir, "Figure_4_heatmap_condition_scenario.png")
    fig.savefig(f4_path, dpi=300)
    plt.close(fig)
    print("Saved:", f4_path)

    # 2. Figure 5: Duration Overhead per Condition
    g_dur = df.groupby("condition")["duration_ms"]
    means_d = g_dur.mean().reindex(present_conds)
    sds_d = g_dur.std(ddof=1).reindex(present_conds).fillna(0)
    meds_d = g_dur.median().reindex(present_conds)

    fig, ax = plt.subplots(figsize=(8.6, 4.6))
    ax.grid(axis="y", alpha=0.3, linestyle="--")
    bars = ax.bar(
        range(len(present_conds)), means_d.values, yerr=sds_d.values, capsize=5,
        color="#3B6998", edgecolor="#0F172A", linewidth=0.7, width=0.58,
    )
    ax.set_xticks(range(len(present_conds)))
    ax.set_xticklabels(present_conds, rotation=16, ha="right", fontsize=10)
    ax.set_ylabel("Synchronization Duration (ms)", fontsize=10.5)
    ax.set_title("Synchronization Duration Overhead per Network Condition (Mean ± SD)", fontsize=11.5, fontweight="bold")
    ymax = float(np.max(means_d.values + sds_d.values)) * 1.16
    ax.set_ylim(0, ymax)
    for idx, (m_val, sd_val, med_val) in enumerate(zip(means_d.values, sds_d.values, meds_d.values)):
        ax.text(
            idx, m_val + sd_val + ymax * 0.018,
            f"{m_val:.0f} ms\n(Med: {med_val:.0f})",
            ha="center", va="bottom", fontsize=8.5,
        )
    fig.tight_layout()
    f5_path = os.path.join(out_dir, "Figure_5_duration_overhead.png")
    fig.savefig(f5_path, dpi=300)
    plt.close(fig)
    print("Saved:", f5_path)

    # 3. Figure 6: Strict Network Retries per Condition (Separated from S3 Dependency Deferral)
    g_ret = df.groupby("condition")["network_retry"]
    means_r = g_ret.mean().reindex(present_conds)
    sds_r = g_ret.std(ddof=1).reindex(present_conds).fillna(0)

    fig, ax = plt.subplots(figsize=(8.6, 4.6))
    ax.grid(axis="y", alpha=0.3, linestyle="--")
    ax.bar(
        range(len(present_conds)), means_r.values, yerr=sds_r.values, capsize=5,
        color="#D97706", edgecolor="#0F172A", linewidth=0.7, width=0.58,
    )
    ax.set_xticks(range(len(present_conds)))
    ax.set_xticklabels(present_conds, rotation=16, ha="right", fontsize=10)
    ax.set_ylabel("Mean Network Retries per Run", fontsize=10.5)
    ax.set_title(
        "Mean Network-Level Retries per Condition (Mean ± SD; Excluding S3 Dependency Deferral)",
        fontsize=11, fontweight="bold",
    )
    ymax_r = max(2.0, float(np.max(means_r.values + sds_r.values)) * 1.18)
    ax.set_ylim(0, ymax_r)
    for idx, (m_val, sd_val) in enumerate(zip(means_r.values, sds_r.values)):
        ax.text(
            idx, m_val + sd_val + ymax_r * 0.02,
            f"{m_val:.2f} ± {sd_val:.2f}",
            ha="center", va="bottom", fontsize=8.8, fontweight="bold",
        )
    fig.tight_layout()
    f6_path = os.path.join(out_dir, "Figure_6_network_retries.png")
    fig.savefig(f6_path, dpi=300)
    plt.close(fig)
    print("Saved:", f6_path)

    # 4. Evidence Dashboard Summary PNG (SyncLog commits + S10 payload isolation)
    if data_dir:
        synclog_files = sorted(glob.glob(os.path.join(data_dir, "sync_logs_*.csv")))
        log_rows = []
        for sf in synclog_files:
            if "historical" in os.path.basename(sf):
                continue
            try:
                sdf = pd.read_csv(sf)
                if not sdf.empty and "condition" in sdf.columns:
                    c_name = str(sdf["condition"].iloc[0])
                    up_ok = int(((sdf["sync_type"] == "upload") & (sdf["success"] == 1)).sum())
                    dn_ok = int(((sdf["sync_type"] == "download") & (sdf["success"] == 1)).sum())
                    log_rows.append((c_name, up_ok, dn_ok, len(sdf)))
            except Exception:
                pass

        fig, ax = plt.subplots(figsize=(11.5, 4.4))
        ax.axis("off")
        table_data = []
        for cond in present_conds:
            sub = df[df["condition"] == cond]
            s10_sub = sub[sub["scenario"] == "S10"]
            s10_kb = (s10_sub["payload_bytes"].mean() / 1024.0) if not s10_sub.empty else 0.0
            up_c, dn_c = "-", "-"
            for c_name, uo, do, _ in log_rows:
                if c_name == cond:
                    up_c, dn_c = str(uo), str(do)
            table_data.append([
                cond,
                f"{int(sub['passed'].sum())}/{len(sub)}",
                f"{sub['duration_ms'].mean():.0f} ± {sub['duration_ms'].std(ddof=1):.0f} ms",
                f"{sub['network_retry'].mean():.2f}",
                f"{sub['request_api'].mean():.2f}",
                f"{s10_kb:.1f} KB",
                f"{up_c} up / {dn_c} down",
            ])
        col_labels = [
            "Condition", "Pass Rate", "Duration (Mean±SD)",
            "Net Retries", "Client HTTP OK", "S10 Payload", "Server SyncLog Commits",
        ]
        tbl = ax.table(cellText=table_data, colLabels=col_labels, loc="center", cellLoc="center")
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(9.2)
        tbl.scale(1.0, 1.8)
        for (row_i, col_i), cell in tbl.get_celld().items():
            if row_i == 0:
                cell.set_facecolor("#14365D")
                cell.set_text_props(color="white", weight="bold")
            elif row_i % 2 == 0:
                cell.set_facecolor("#F8FAFC")
        ax.set_title(
            "Round-2 Empirical Execution & Server SyncLog Verification Summary (JACOST-1683)",
            fontsize=12, fontweight="bold", pad=12,
        )
        fig.tight_layout()
        ev_dir = os.path.join(os.path.dirname(out_dir), "screenshots")
        os.makedirs(ev_dir, exist_ok=True)
        ev_path = os.path.join(ev_dir, "bukti_ringkasan_eksekusi_dan_synclog.png")
        fig.savefig(ev_path, dpi=220)
        plt.close(fig)
        print("Saved:", ev_path)


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res_csv = sys.argv[1] if len(sys.argv) > 1 else os.path.join(base_dir, "data", "results.csv")
    fig_dir = os.path.join(base_dir, "figures")
    dat_dir = os.path.join(base_dir, "data")
    generate_figures(res_csv, fig_dir, dat_dir)
