[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24916981.svg)](https://doi.org/10.5281/zenodo.24916981)

# Empirical Consistency Evaluation of a Server-Win Synchronization Protocol under Degraded Networks - Replication Package

Replication package, fault-injection driver, Laravel synchronization service excerpts, SQL consistency audit queries, raw experimental CSVs (`1,650` primary runs + `330` ablation baseline runs), server-side MySQL `SyncLog` commit exports (`9,600` rows total: `8,640` primary + `960` baseline), raw terminal execution logs, visual test proofs, statistical analysis scripts, and figure generators for:

> **Empirical Consistency Evaluation of a Server-Win Synchronization Protocol under Degraded Networks** (JACOST Manuscript ID: `1683`)

---

## Verified Experimental Summary

| Condition | Pass Rate [95% Wilson CI] | Duration Mean ± SD (ms) | Median (IQR) (ms) | Strict Net Retries | Completed Proxy Req/Run | S10 Payload | Server `SyncLog` Commits (`success=1`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Normal** | 330/330 [98.8%, 100.0%] | 860 ± 283 | 781 (361) | 0.00 ± 0.00 | 2.91 | 339.8 KB | 960 (630 up / 330 down) |
| **High latency** | 330/330 [98.8%, 100.0%] | 2,291 ± 605 | 2,326 (1,293) | 0.00 ± 0.00 | 2.91 | 339.8 KB | 960 (630 up / 330 down) |
| **Packet loss** | 330/330 [98.8%, 100.0%] | 2,269 ± 1,660 | 1,921 (1,825) | 0.00 ± 0.00 | 2.91 | 339.8 KB | 960 (630 up / 330 down) |
| **Connection reset** | 330/330 [98.8%, 100.0%] | 12,706 ± 3,689 | 12,640 (7,662) | 11.64 ± 3.17 | 0.00 | 0.4 KB* | 4,800 (3,150 up / 1,650 down) |
| **Repeated disconnection** | 330/330 [98.8%, 100.0%] | 5,335 ± 2,087 | 5,546 (5,198) | 1.91 ± 0.79 | 2.91 | 339.8 KB | 960 (630 up / 330 down) |
| **Partial Ablation Baseline (`SYNC_LWW=true`, Normal)** | 240/330 | — | — | 0.00 ± 0.00 | 2.91 | 339.8 KB | 960 (630 up / 330 down) |

- **Overall Primary Correctness**: `1,650 / 1,650 = 100.00%` (`95% Wilson CI [99.77%, 100.00%]`, zero invariant violations across all 55 condition × scenario cells).
- **Kruskal-Wallis Omnibus**: Duration `H(4) = 1,344.94, p = 6.00e-290, ε² = 0.8152`; Strict Network Retries `H(4) = 1,619.20, p < 0.001, ε² = 0.9819` (S3's deterministic `1.00` dependency retry is reported separately).
- **Partial Ablation Baseline**: Failed consistently (`0/30`) on **S5** (`I5`), **S6** (`I4`), and **S7** (`I7`) while passing `30/30` on `S0–S4, S8–S10`.
- `*Connection reset`: Downstream `TCP RST` severs proxy HTTP download responses (`0.4 KB` outbound upload recorded); out-of-band direct verification confirms `30/30` post-recovery payload readiness on `S0`, `S3`, and `S10`.

---

## Repository Structure

```text
p5m-offline-sync-evaluation/
├── README.md                              # Methodology, topology, exact verification stats & reproduction commands
├── CITATION.cff                           # Citation metadata for GitHub & Zenodo
├── LICENSE                                # MIT License
├── .gitignore
├── server-excerpts/
│   ├── OperatorSyncService.php            # Server-win transactional conflict-resolution & UUID idempotence guards
│   ├── SyncController.php                 # /api/sync/upload & /api/sync/download controllers + SyncLog commit recording
│   └── ExperimentSeeder.php               # Deterministic seed data (2 operators, 5 ICT users, 2 meeting types)
├── harness/
│   ├── driver.py                          # Programmatic test driver & Toxiproxy controller (env-configurable paths)
│   └── invariants_check.sql               # Server-side SQL consistency invariant audit queries (I1–I11)
├── analysis/
│   ├── analisis_statistik.py              # Shapiro-Wilk, Levene, Kruskal-Wallis (ε²), Mann-Whitney U, Cliff's δ, Wilson CI
│   └── grafik.py                          # 300-DPI figure & verification dashboard generator
├── data/
│   ├── results.csv                        # 1,650-run merged primary dataset (5 conditions × 11 scenarios × 30 runs)
│   ├── r_normal.csv                       # Normal (330 runs)
│   ├── r_high_latency.csv                 # High latency (330 runs)
│   ├── r_packet_loss.csv                  # Packet loss via Clumsy 0.3 (330 runs)
│   ├── r_connection_reset.csv             # Connection reset via Toxiproxy reset_peer (330 runs)
│   ├── r_repeated_disconnection.csv       # Repeated disconnection via proxy toggle (330 runs)
│   ├── results_baseline_lww.csv           # 330-run partial domain-logic ablation baseline (SYNC_LWW=true)
│   ├── sync_logs_all_conditions.csv       # Merged 8,640 primary server SyncLog commit records
│   ├── sync_logs_normal.csv               # 960 SyncLog rows (Normal)
│   ├── sync_logs_high_latency.csv         # 960 SyncLog rows (High latency)
│   ├── sync_logs_packet_loss.csv          # 960 SyncLog rows (Packet loss)
│   ├── sync_logs_connection_reset.csv     # 4,800 SyncLog rows (proving upstream commit before TCP RST)
│   ├── sync_logs_repeated_disconnection.csv # 960 SyncLog rows (Repeated disconnection)
│   ├── sync_logs_baseline_lww.csv         # 960 SyncLog rows (Partial ablation baseline)
│   └── statistical_report_round2.txt      # Complete statistical output generated from results.csv
├── logs/
│   ├── 00_smoke.log                       # Pre-experiment smoke verification (S0, S3, S8, S10)
│   ├── 01_normal.log                      # Normal campaign execution log
│   ├── 02_high_latency.log                # High latency campaign execution log
│   ├── 03a_connection_reset.log           # Connection reset campaign execution log
│   ├── 04_repeated_disconnection.log      # Repeated disconnection campaign execution log
│   ├── 05_packet_loss.log                 # Packet loss campaign execution log
│   └── 06_baseline_lww.log                # Partial ablation baseline execution log
├── figures/
│   ├── Figure_1_system_architecture.png   # P5M offline-first architecture diagram
│   ├── Figure_2_sync_flow.png             # Server-win conflict resolution flowchart
│   ├── Figure_3_experiment_topology.png   # Local LAN + Toxiproxy + Clumsy testbed topology
│   ├── Figure_4_heatmap_condition_scenario.png # 5 × 11 matrix heatmap (Mean±SD duration & pass count)
│   ├── Figure_5_duration_overhead.png     # Condition duration overhead (Mean ± SD & Median)
│   └── Figure_6_network_retries.png       # Strict network retries (excluding S3 dependency deferral)
└── screenshots/
    ├── Pengujian0.png                     # Smoke test verification screenshot
    ├── Pengujian1.png                     # Normal condition execution screenshot
    ├── Pengujian2.png                     # High latency execution screenshot
    ├── Pengujian3A.png                    # Connection reset execution screenshot
    ├── Pengujian3B.png                    # MySQL SyncLog proof screenshot (3,150 upload / 1,650 download commits)
    ├── Pengujian4.png                     # Repeated disconnection execution screenshot
    ├── Pengujian5awal.png                 # Clumsy 0.3 active Packet loss start proof (Port 21000, Drop 10.0%)
    ├── Pengujian5akhir.png                # Clumsy 0.3 active Packet loss completion proof
    ├── Pengujian6.png                     # Partial ablation baseline screenshot (SYNC_LWW=true, S5-S7=0/30)
    ├── Pengujian7GabungData.png           # Merged statistics & verification terminal screenshot
    └── bukti_ringkasan_eksekusi_dan_synclog.png # Auto-generated SyncLog & metric summary dashboard
```

---

## Reproducing Statistics, Figures, and Live Runs

1. **Install Python dependencies**:
   ```bash
   pip install requests mysql-connector-python pandas numpy scipy matplotlib
   ```
2. **Recompute statistics & regenerate figures from the published CSVs**:
   ```bash
   python analysis/analisis_statistik.py data/results.csv data/results_baseline_lww.csv
   python analysis/grafik.py data/results.csv
   ```
3. **Execute the live fault-injection campaign** (set `P5M_PHP_EXE` and `P5M_LARAVEL_DIR` environment variables):
   - Start MySQL (`127.0.0.1:3306`), Laravel (`php artisan serve --host=127.0.0.1 --port=8000 --no-reload`), and Toxiproxy (`toxiproxy-server -host 127.0.0.1 -port 8474`).
   - Run clean isolated condition runs with `harness/driver.py`:
     ```bash
     python harness/driver.py --condition "Normal" --runs 30 --reset-db --out data/r_normal.csv --synclog-out data/sync_logs_normal.csv
     ```
     (Similarly for `High latency`, `Connection reset`, `Repeated disconnection`, `Packet loss` with Clumsy 0.3 active on TCP port `21000` with `Drop = 10.0%`, and baseline with `SYNC_LWW=true` on the Laravel server).
