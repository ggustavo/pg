# Buffer Management Research on PostgreSQL 19: Official Summary

Updated on 2026-12-07. Read this file first.

New experiments run through **benchlab** (`benchlab/README.md`): runbooks, executions and the comparison page on port 5050. Every experiment before 2026-12-06 was measured with the older scripts (`4_benchbase_test.sh`, `5_battery.sh`, `6_paired.sh` and ad hoc battery scripts, now in `Shared/legacy_experiments/_scripts/`). Their batteries live in `Shared/legacy_experiments/` (index: `Shared/legacy_experiments/index.md`) and are not imported into benchlab.

## Goal and fair-comparison rules
- Design a **new, original buffer replacement policy** (in the CLOCK / EBRES / PBM line) for a research paper. PostgreSQL is only the validation engine.
- Every new policy starts from the clean commit `f8d8ce3e23` (`PG19_BASE`). It adds only its own GUC parameters, off by default (off = identical to the baseline).
- **No warm-up (`<warmup>0</warmup>`)**: disk counters, throughput and latency cover the same window from a cold cache.
- **Workload priority**: YCSB-B decides the triage; TPC-C and TPC-H are for promising candidates.
- **Versions and parameters** (user decision, 2026-12-06): a version is a frozen binary with a description, its branch and commit. Runtime parameters (for example `shared_buffers`) may be passed to `start.sh -c`. benchlab records them with each result and they are part of the condition that groups results, so different values are never averaged together.

## Current state
| Item | State |
|---|---|
| Clean baseline (CLOCK) | `PG19_BASE`, commit `f8d8ce3e23` (port 5432) |
| PBM baseline on PG19 | `algorithms/pbm` (branch `pbm-port-validade`); measured versions built from `pbm-port`, commit `b50557480e` (port 5433). Validated and closed (`pbm_off_2026_12_02_15_06`, `pbm_all_2026_12_02_15_08`, `pbm_all_nostack_2026_12_02_15_10`) |
| Original PBM on PG14 | Isolated in `Shared/pg14_pbm/` (`REL_14_STABLE` `804a507922` vs. `pbm_part4` `4c71828682`, ports 5434/5435). Used only to validate the port, out of benchlab. Validated on YCSB-B (same −10.5 % gain and the same `bgwriter` stall) |
| Frozen data packages | In `snapshots/`: `data_ycsb_scale_factor_1000`, `data_tpcc_scale_factor_10`, `data_tpch_scale_factor_1`, `data_tpch_micro_scale_factor_10`, `data_tpch_mixed_scale_factor_10`. Do not recreate without the user's request |
| Consolidated results | `Shared/research/analyses/01-baseline-clock-vs-pbm.md` |
| Next step | EXP-18 closed (2026-12-11), §13 of `research/analyses/01-baseline-clock-vs-pbm.md`: by the criterion the target is whole-group eviction (category A 94.6 % of OPT-avoidable 1–10 s misses, but A is structural, 127/128); pages of groups brought down by a `seq` victim are 2× more often OPT-avoidable than `nr`; M6 out as a component (B −3 %). Draft EXP-19 (keep recently used pages of an evicted group, `pbm_group_keep_recent_ms`) awaits the user's approval |

## Operating protocol
- **Build (`PG-Dev`, `benchlab/scripts/compile.sh <algorithm> --description "..."`)**: one folder per algorithm in `algorithms/` (`new_algorithm.sh <name> [from]`); creates a named version with its UTC build time in `versions/`, freezing binaries, commit, branch, description and `benchlab/config/algorithms/<name>.conf`. Do not change `CATALOG_VERSION_NO`, to stay compatible with the frozen packages. Never run `make clean/distclean` or `make check` at the root of `PG19_BASE`.
- **Measurement (benchlab runbooks)**: each measurement is `restore.sh` (SHA-256 checked), `start.sh`, `benchmark.sh`, `save.sh` (checks the server log) and `stop.sh`. See `benchlab/README.md`.
- **Common configuration (`benchlab/config/benchmark_pg.conf`)**: `shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`, `log_checkpoints=on`; `io_method=worker` is the server default.
- **CPU split and lock**: PostgreSQL on cores 0–1; BenchBase, agents, the runner and the web app on cores 2–3. One build or measurement at a time under `/tmp/pg_benchbase_openbot.lock` (never PG19 and PG14 at the same time).

## Where things are
| Content | Location |
|---|---|
| benchlab (runbooks, actions, catalog, web) | `pg/benchlab/` |
| benchlab executions and state | `pg/benchlab/data/` (ignored by Git) |
| Batteries before 2026-12-06 | `Shared/legacy_experiments/` (`index.md`; old smoke rounds and BenchBase leftovers in `_other/`, old measurement scripts in `_scripts/`) |
| Thesis author's material | `Shared/legacy_experiments/_author/` (`postgres-test-scripts/`, `benchbase-pbm/`: the author's BenchBase fork, still used by benchlab for `tpch_micro` and `tpch_mixed`) |
| PG14 original environment | `Shared/pg14_pbm/` |
| Summaries of papers | `Shared/research/summaries/` |
| PBM behaviour and anomalies | `Shared/research/pbm/` |
| Consolidated analysis | `Shared/research/analyses/` |
| Ideas for the new policy and paper notes | `Shared/research/ideas/` |
| Queue and approved plans | `Shared/research/plans/` (`ORDEM.md`) |
| Original PDFs | `biblioteca/artigos/` in the Researcher's folder |

## benchlab experiments

### EXP-13 (2026-12-06/07): Q1/Q6 scan micro-benchmark with CPU, PBM19 vs. CLOCK (TPC-H SF 10)
Plan: `Shared/research/plans/EXP-13-MICRO-SF10-BENCHLAB-CPU.md`. Execution #7 (`exp13_micro_sf10`, 18 rounds ABBAAB, no anomaly). Same declared deviations as EXP-11. Paired values; details in `research/analyses/01-baseline-clock-vs-pbm.md` section 9.

| Streams | Hit ratio CLOCK -> PBM | Δ hit (pp), CI95 | Δ volume read | Δ time | Δ PostgreSQL CPU |
|---|---|---|---|---|---|
| 2 | 23.2 -> 45.9 | +22.7 [+18.6; +26.9] | -29.6 % | +12.1 % | +38 s |
| 4 | 31.5 -> 54.1 | +22.6 [+17.9; +27.3] | -33.0 % | +11.2 % | +69 s |
| 8 | 28.6 -> 52.5 | +23.9 [+22.1; +25.6] | -33.4 % | +11.7 % | +143 s |

- benchlab reproduces EXP-11 (within 1.8 pp) and the thesis hit-ratio criterion at all 3 levels.
- PostgreSQL used 1.97-1.99 of its 2 cores in every round, with no disk wait: PBM is slower because it spends ~12 % more CPU. The hypothesis "split reads cause disk wait" is rejected. The pre-set CPU criterion is degenerate under CPU saturation.
- About 1/4 of the extra CPU is kernel time that follows the number of read requests (estimate from vmstat); the rest was not separated.
- benchlab did not read time and request count from the author's BenchBase; fixed on 2026-12-07 and execution #7 re-ingested.

### EXP-14 (2026-12-07/08): BAC, new replacement policy, same micro-benchmark as EXP-13
Plan and iteration log: `Shared/research/plans/EXP-14-BAC-CICLO-MICRO-SF10.md`; analysis: `research/analyses/02-bac.md`. Code: branch `exp/bac`, commit `1ae4843b12`, version `bac_2026_12_07_21_41`. Only BAC was measured (3 rounds per level), against the fixed CLOCK and PBM reference of execution #7 (not rerun). Final execution #29, no PANIC/TRAP/ASSERT/FATAL.

| Streams | Hit ratio CLOCK / BAC / PBM | Time s CLOCK / BAC / PBM | PostgreSQL CPU s CLOCK / BAC / PBM | Mean read KiB BAC |
|---|---|---|---|---|
| 2 | 23.2 / 41.7 / 45.9 | 157.7 / 154.7 / 176.7 | 312.6 / 307.8 / 351.0 | 102.5 |
| 4 | 31.5 / 47.5 / 54.1 | 310.0 / 308.3 / 344.7 | 617.4 / 614.0 / 686.7 | 106.0 |
| 8 | 28.6 / 47.3 / 52.5 | 619.0 / 611.0 / 691.3 | 1236 / 1218 / 1379 | 111.3 |

| Iteration (execution) | Hit ratio 2/4/8 streams | Time vs. CLOCK 2/4/8 |
|---|---|---|
| 1 (#17) | 23.7 / 34.8 / 30.6 | +4.0 / +4.6 / +4.4 % |
| 2 (#21) | 24.5 / 31.2 / 30.9 | +3.8 / +4.4 / +4.2 % |
| 3 (#23) | 28.1 / 33.1 / 34.0 | +3.2 / +4.5 / +3.4 % |
| 4 (#25) | 38.6 / 41.5 / 42.2 | +0.6 / +2.5 / +1.0 % |
| 5 (#27) | 37.6 / 42.4 / 41.1 | 0.0 / +1.2 / +0.6 % |
| 6 (#29) | 41.7 / 47.5 / 47.3 | -1.9 / -0.5 / -1.3 % |

- H14 (hit >= CLOCK + 11 pp, time <= CLOCK + 1 %, CPU <= CLOCK + 3 %): met at all 3 levels.
- H14b (hit >= PBM, time <= CLOCK + 1 %): not met; 4.3 / 6.6 / 5.2 pp short of PBM.
- The time differences against CLOCK are small; the 95 % interval excludes zero only at 8 streams.
- Negative results, left off by default: ring admission and the dead-extent queue.
- Limits: tuned and measured on this single workload only; several release-test thresholds were changed after seeing data (declared in section 11 of the plan). Not merged as champion.

### EXP-15 (2026-12-10): quick PBM autopsy, same micro-benchmark, 4 streams
Plan: `Shared/research/plans/EXP-15-AUTOPSIA-RAPIDA-PBM.md`; analysis: §10 of `research/analyses/01-baseline-clock-vs-pbm.md`. Part A: execution #30 (`pbm_all_2026_12_02_15_08`, 7 rounds). Part B: execution #31 (`pbm_2026_12_10_08_16`, test-only autopsy counters, commit `38b40cd4d4`, 2 rounds). No PANIC/TRAP/SEGV/FATAL, `pbm.invariants` = 0. 2 rounds per arm, no CI: an indication for choosing the next plan, not paper numbers.

| Arm | Hit % | Time vs ref | CPU vs ref | Read requests vs ref |
|---|---|---|---|---|
| A0 anchor | 53.3 | +1.3 % | +1.1 % | −3.8 % |
| A1 whole block group | 53.4 / 55.0 | −7.4 / −9.8 % | −7.5 / −9.8 % | −55 / −56 % |
| A2 3 samples | 44.7 / 42.8 | ~0 % | −0.1 / −0.2 % | +70 / +81 % |
| A3 8 victims | 41.1 / 39.2 | −1.1 / −1.4 % | −1.3 / −1.6 % | +108 / +93 % |

- A1 passes (vs. CLOCK: time +1.6 %, was +11.5 %; hit +22.7 pp; pages read −33 %). A2/A3 fail (hit −9 to −15 pp, CPU gain < 3 %).
- Part B (share of misses, lower bound because 11 % of ghost entries were overwritten): re-read of a page evicted as "nobody requests" 59.9 %; re-read of a requested page before its predicted time 19.9 %; index/trailing/random 0; BRIN < 0.1 %.
- Queue: M13 (group as unit + group frequency, M1/M8/M6 folded in) goes up; M5 and M7 drop.

### EXP-16 (2026-12-10): PBM-G (whole 1 MiB group eviction) and group frequency, same micro-benchmark
Plan: `Shared/research/plans/EXP-16-PBM-GRUPO-COM-MEMORIA.md`; analysis: §11 of `research/analyses/01-baseline-clock-vs-pbm.md`. Step 1: execution #32 (`pbm_all_2026_12_02_15_08`, `pbm_evict_whole_block_group=on`, n = 3 per level). Step 2: execution #33 (`pbmg_2026_12_10_16_30`, branch `exp/pbmg`, commit `b78d8316d8`, 10 rounds). No PANIC/TRAP/SEGV/FATAL, `pbm.invariants` = 0.

- **Step 1, PBM-G confirmed at 2/4/8 streams** vs. PBM (EXP-13): read requests −48 / −56 / −61 %, hit +0.3 / +1.0 / +1.2 pp, time and CPU −9 to −11 %. vs. CLOCK: hit +23 / +23 / +25 pp, time −0.6 / +1.4 / +1.0 %. PBM-G becomes the PBM reference.
- **Step 2 (4 streams), H16 discarded:** G3 (group frequency + scan-shift fix) vs. PBM-G: hit +0.87 pp (55.7 vs. 54.9), below the +1 pp discard line; 1 of 3 rounds above the PBM-G maximum; re-reads of "nobody requests" pages −6.4 % per miss (target −20 %); CPU −3.5 %. Frequency alone (G1) ≈ +0.4 pp. Step 3 not run.
- Open: the scan-shift fix (M6) may be worth ~+3 pp (post hoc, session effect not excluded). Queue: M13, M8, M12c drop; PBM-G stays. n = 1–3 per arm, no CI.

### EXP-17 (2026-12-11): hit-ratio ceiling (Belady OPT) and interleaved M6 control, same micro-benchmark
Plan: `Shared/research/plans/EXP-17-TETO-OPT-E-CONTROLE-M6.md`; analysis: §12 of `research/analyses/01-baseline-clock-vs-pbm.md`. Part B: execution #34 (`pbmg_2026_12_10_21_45`, commit `fa29da9deb`, test-only access trace). Part A: execution #35 (8 interleaved rounds). 4 streams, no PANIC/TRAP, `pbm.invariants` = 0.

- **Trace validated:** simulated CLOCK 27.79 % vs. measured 27.77 %; 24,155,573 user accesses = counters (0 %).
- **Ceiling:** OPT 64.31 % (PBM-G trace) and 61.11 % (CLOCK trace); LRU/CLOCK simulated ~33 % / ~28 %; compulsory-miss ceiling 95.4 %. Headroom of PBM-G to OPT: 6.3 to 9.5 pp vs. 54.86 % (moderate, the Q1/Q6 micro stays); 10.3 pp vs. the 54.02 % measured in the same round. Interleaving order across streams alone moves simulated CLOCK by +5.6 pp.
- **M6 (scan-shift fix) inconclusive:** G2 vs. G0 +1.56 pp (54.41 vs. 52.85), CPU -0.7 %; smallest G2 round beats the largest G0 round by 0.02 pp. Reference stays PBM-G; M6 goes to limitations and is kept as an ablation arm.
- **Stop criterion:** G0 vs. old PBM-G binary +2.92 pp (driven by one 57.99 % round; old rounds differ 4.4 pp); judged noise, code diff reviewed (only observation refactoring plus M6 behind a GUC). No M6 number of Part A used as proof. Rule from now on: compare only inside one binary, interleaved, >= 3 rounds per arm.
- Misses OPT avoids: 62 % are re-reads within 1-10 s that PBM-G evicts, 37 % re-reads within 10-60 s. n = 1 trace per policy.
- Next: draft EXP-18 (which PBM-G decision loses pages re-read within 1-10 s) awaits the user's approval.

### EXP-18 (2026-12-11): diagnosis of the misses the OPT avoids (which PBM-G decision loses re-read pages)
Plan: `Shared/research/plans/EXP-18-DIAGNOSTICO-FALTAS-QUE-O-OPT-EVITA.md`; analysis: §13 of `research/analyses/01-baseline-clock-vs-pbm.md`. Execution #36 (`pbmg_2026_12_11_21_05`, commits `585a5f79b7` and `9b0e611a76`), arms D0 = PBM-G and D2 = PBM-G + M6, 1 round each, 4 streams, autopsy and trace on. Diagnosis only, no performance claim.

- **Validation (plan §5) passed in both arms:** records with the miss bit vs. `found = 0` differ by -0.03 %; `aut_calls` equals the coded records; `aut_miss_first + sum(aut_reread_*)` equals `aut_calls`; OPT 61.57 % (D0) and 64.05 % (D2), inside 60 to 66 %.
- **Categories (misses the OPT avoids, D0 / D2):** A whole group 3,895,195 (92.1 %) / 3,259,384 (92.5 %); E2 lost ghost 300,848 (7.1 %) / 236,683 (6.7 %); C nobody requests 0.5 % / 0.4 %; B early + late 0.3 % / 0.3 %.
- **Decision by the criterion:** target of EXP-19 = whole-group eviction. Caveat (§13.3): share A is structural (127/128 = 99.22 % among classified misses, avoidable or not), so the criterion would fire on any result; design error of the plan, recorded.
- **Real signal (§13.4):** a group brought down by a `seq` victim becomes a miss the OPT avoids in 63 % of cases vs. 33 % for `nr` (D0).
- **M6:** category B fell only 3.0 % (11,255 to 10,915), below the 30 % cut; M6 stays out of the next policy. Late-B zero in D0 matches the doubled x128 shift (hypothesis, not yet confirmed in the code by PG-Dev).
- Not verified: T1 (`test_pbm_state`), CPU cost under real load. n = 1 round per arm: design indication, not a paper result.
- Next: draft EXP-19 (`pbm_group_keep_recent_ms`, arms K0/K2/K5, 3 interleaved rounds each) awaits the user's approval.

## Legacy experiments (before benchlab)

All paths below are relative to `Shared/legacy_experiments/` unless they start with `Shared/`.

### EXP-09 (2026-12-04): PBM19 × PBM14 validation matrix
- Plan: `Shared/research/plans/EXP-09-MATRIZ-PG14-PG19.md`.
- PG19 (YCSB-A, R1): `ycsb_a/scale_factor_1000/ex_2026-12-04_1001_EXP09_R1_base-vs-pbmall/`.
- PG14 (R2 to R5): see `Shared/pg14_pbm/EXPERIMENTS.md`.
- The YCSB-A weights (50/50) were used only during R1 and R2 and went back to 95/5 in both environments (checked with `grep`).

### EXP-10 (2026-12-04): serial TPC-H diagnosis, PBM19 × pbm_all
- Plan: `Shared/research/plans/EXP-10-DIAGNOSTICO-TPCH-SERIAL.md`. Results in `index.md` (EXP-10 section) and in the folders `ex_2026-12-04_15*/16*_EXP10_*`.
- Finished with RC=0 and no guards: D0-19, D1-19, D2-19 (each with `summary.md`, `rounds_metrics.csv` and `pg_stat_statements.json` in every round).
- D3-19 (empty `debug_io_direct`): finished in `tpch/scale_factor_1/ex_2026-12-04_1702_EXP10_EXP10_D3-19_pbmoff-vs-pbmall/`, 6 rounds, RC=0, no guards. The first attempt (with `off`) failed at start-up and its folder was removed.

### EXP-11 (2026-12-05): reproduction of the thesis micro-benchmark, PBM19 (TPC-H SF 10)
- Plan: `Shared/research/plans/EXP-11-REPRODUCAO-MICRO-TESE-SF10.md`. Results in `index.md` (EXP-11 section).
- Batteries M19-2, M19-4 and M19-8 (ABBAAB, 6 rounds each, no guards, Bitmap plan via `l_brin_sd` in all of them): `tpch_micro/scale_factor_10/ex_2026-12-05_0937_EXP11_M19-2_base-vs-pbmall`, `ex_2026-12-05_1018_EXP11_M19-4_base-vs-pbmall`, `ex_2026-12-05_1113_EXP11_M19-8_base-vs-pbmall`.
- Declared deviations: `shared_buffers=2560MB`, `random_page_cost=1.1`, `enable_seqscan=off` in the 4 arms (3 exceptions, EXP-11 only); `pbm_evict_use_freq=off` in the PBM.
- Package: `snapshots/data_tpch_micro_scale_factor_10.tar.zst` (4.4 GB).

### EXP-12 (TPC-H mixed Q1–Q16, SF 10)

Plan: `research/plans/EXP-12-REPRODUCAO-TPCH-MISTO-SF10.md`. Package `data_tpch_mixed_scale_factor_10` (same rows as the micro package; BRIN `pages_per_range=32`; `pg_trgm` installed). The author's BenchBase (`bb32032adff6`), `shared_buffers=2560MB`, `random_page_cost=1.1`, no `enable_seqscan=off`, no warm-up. Main metric: hit ratio (heap+idx) of `pg_statio_user_tables`. Paired Δ in pp, CI95 with t = 4.303 (3 pairs); "agrees" = |Δ − author| ≤ 2.0 pp. The verdict belongs to the Researcher. EXPLAIN Q1–Q16 identical between arms A/B/C in each version (`_other/results_smoke/EXP12_P3`).

| Battery | Folder | Arm | Δ hit (pp), CI95 | Author (pp) | \|Δ−author\| | Variation between rounds | State |
|---|---|---|---|---|---|---|---|
| X19-2 (2 streams, ABBAAB) | `tpch_mixed/scale_factor_10/ex_2026-12-05_1817_EXP12_X19-2_base-vs-pbmall` | B pbmall | −1.17 [−2.73 ; +0.39] | −1.51 | 0.34 | base 0.14 %; PBM 1.47 % | 6 rounds; round 6 resumed after a crash |
| X19-4 (4 streams, ABCCBAABC) | `tpch_mixed/scale_factor_10/ex_2026-12-05_2013_EXP12_X19-4_base-vs-pbmall-pbmnf` | B pbmall | +0.39 [−3.89 ; +4.67] | −1.55 | 1.94 | PBM 3.31 % (finding) | 9 rounds |
| X19-4 | (same) | C pbmnf | −1.07 [−7.12 ; +4.98] | −1.75 | 0.68 | pbmnf 6.16 % (finding) | 9 rounds |
| X19-8 (8 streams, ABBAAB) | `tpch_mixed/scale_factor_10/ex_2026-12-05_2252_EXP12_X19-8_base-vs-pbmall` | B pbmall | −1.42 [−1.85 ; −0.98] | −0.81 | 0.61 | base 0.59 %; PBM 1.02 % | 6 rounds |
| X14-4 (4 streams, ABCCBAABC) | `Shared/pg14_pbm/experiments/tpch_mixed/scale_factor_10/ex_2026-12-06_0153_EXP12_X14-4_base-vs-pbm4-pbm4nf` | B pbm4 | −1.83 [−4.05 ; +0.38] | −1.55 | 0.28 | base 0.83 %; pbm4 1.36 % | 9 rounds |
| X14-4 | (same) | C pbm4nf | −3.21 [−6.60 ; +0.19] | −1.75 | 1.46 | pbm4nf 3.00 % | 9 rounds |

Notes: every battery without anomaly and with zero guards. Three pairs per arm: most CI95 include zero, so "agrees" holds only by the 2.0 pp criterion. PBM variation above 3 % (X19-4) is a finding for the Researcher to analyse. The X19-2 resumption is recorded in that folder's `summary.md`. Release round (P3b, CLOCK PG19 2 streams, 169.55 GiB, hit ratio 0.7819) outside the batteries, in `_other/results_smoke/EXP12_P3`.
