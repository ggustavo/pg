# Diário e Protocolo de Pesquisa — Otimização de Memória PostgreSQL 19

> 01/12: os resultados brutos citados abaixo (`benchbase-postgres/results/`) foram apagados a pedido do usuário. Os ciclos #1 a #4 usaram o modelo antigo (`PG19_NEW` e troca de branch); o modelo atual de versões nomeadas está no `README.md`.

## Objetivo
Otimizar o gerenciamento de memória e buffer manager do **PostgreSQL 19** (`PG19_NEW`, porta `5433`) em comparação com a baseline intocável (`PG19_BASE`, porta `5432`), reduzindo I/O físico e melhorando throughput e latência em cargas OLAP/OLTP.

**Escopo a partir do Ciclo #4 (regra do usuário, 30/11)**: o objetivo é uma nova política de gerenciamento de buffer para artigo (linha CLOCK / EBRES / PBM). Cada experimento parte da base limpa `f8d8ce3e23`, compara com parâmetros idênticos e só acrescenta GUCs da própria abordagem. Campeão desta linhagem: `EXP-00-AA`. Prioridade de workload: `ycsb` > `tpcc` > `tpch` (controle). Isto substitui a prioridade de `tpch` descrita abaixo.

---

## Prioridade e Integridade dos Dados
1. **Prioridade #1 — `tpch`** (workload analítico *read-only*, foco em scans e pressão no buffer pool).
2. **Workloads de escrita (`tpcc`, `ycsb`)**: sempre restaurar a base de dados a partir de um banco template limpo (`<workload>_clean`) antes de cada execução via:
   ```sql
   CREATE DATABASE <workload> WITH TEMPLATE <workload>_clean STRATEGY FILE_COPY;
   ```
   Isso garante que alterações feitas por um experimento anterior nunca contaminem os resultados do próximo experimento.

---

## Regras Invioláveis
- **Baseline intocável**: nunca alterar código-fonte ou arquivos versionados dentro de `PG19_BASE`. Parâmetros comuns de runtime entre `5432` e `5433` são aplicados igualmente via `benchmark_pg.conf` no `start.sh`.
- **Benchmarks sempre sequenciais**: nunca executar testes nas portas `5432` e `5433` simultaneamente para evitar contaminação de CPU e I/O na VPS.
- **Estatísticas completas de I/O**: coletar sempre `track_io_timing=on`, `track_wal_io_timing=on`, `pg_stat_io`, `pg_stat_checkpointer` e `pg_stat_wal`, além das estatísticas padrão coletadas pelo Benchbase.
- **Controle modular em `PG19_NEW`**: toda mudança em C no `PG19_NEW` deve ser controlada por parâmetro GUC e validada (compilação limpa + sanidade) antes do benchmark.

---

## Roadmap de Experimentos
1. **`EXP-00-AA`** *(concluído — baseline inicial)*: Calibração do ambiente na Etapa 1 — ativação de estatísticas de I/O (`pg_stat_io`, `pg_stat_checkpointer`, `pg_stat_wal`, `track_io_timing`, `track_wal_io_timing`), validação de `debug_io_direct=data`, suporte a backup/restore via template limpo para workloads de escrita (`tpcc`, `ycsb`), trava anti-concorrência (`flock`), calibração de `tpch` (SF=1) e teste A/A sequencial (`5432` vs `5433`).
2. **`EXP-01-OPT1A` (`OPT_1a`) — Ghost List (`CXBGhostArray`)** *(concluído — descartado)*: Cache de metadados lock-free / 2-way set-associative com boost de `usage_count` em re-acessos recentes no `PG19_NEW`.
3. **`EXP-02-PROB-CLOCK` — Admissão Probatória + Prioridade de Índices + `usage_count` Estendido** *(concluído — descartado)*: Proteção de índices (`index_init=2..3`), teto estendido (`max=12..15`) e admissão probatória de heap (`heap_init=0..1`) em `IOCONTEXT_NORMAL`.
4. **`EXP-03-INDEX-AIO-PREFETCH` — `ReadStream` + AIO Prefetch em B-Tree Index Scans** *(concluído — resultado de engenharia preservado na branch `PG19_NEW` `29253e7750`, **fora da linhagem do artigo**)*: Look-ahead não destrutivo em `BTScanOpaqueData->currPos.items[]` via `ReadStream` (`READ_STREAM_DEFAULT | READ_STREAM_USE_BATCHING`) e `io_method=worker` no TPC-H SF=1 (`Throughput +69,33%`, `read_time -54,14%`).
5. **`EXP-04-EBRES-SWEEP` — Escolha em janela da varredura com predição EWMA de reuso** *(concluído — descartado)*: `exp/ebres-sweep` (`412db4cb98`), YCSB-B. Próximo passo sugerido: revisar o sinal da penalidade de página suja e isolar com `ebres_dirty_penalty=1`.
6. **Backlog / Onda 2**: `OPT_1d` (otimização de contenção/CAS em read hits), S3-FIFO / CLOCK-Pro / Clean-First Eviction em OLTP.

---

## Registro de Experimentos

| Código | Fase | Workload | Hipótese / Alteração | GUC Config | Base (req/s) | New (req/s) | Delta % | Hit Ratio (Base / New) | I/O Reads (Base / New) | Read Time ms (Base / New) | Status | Decisão | Observações |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `EXP-00-AA` | `stage_1_calibration` | `tpch` | Teste A/A (`PG19_BASE` vs `PG19_NEW` idênticos) com métricas completas de I/O e `debug_io_direct=data` | `benchmark_pg.conf` (`shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`, `log_checkpoints=on`) | 0.16736 | 0.16199 | -3.21% | 60.79% / 60.59% | 4.155.232 / 4.148.175 (-0.17%) | 308.343 / 318.804 (+3.39%) | Concluído | Calibrado | 5 rodadas limpas SF=1 (2×5432, 3×5433); trava `flock` adicionada |
| `EXP-01-OPT1A` | `opt_1a_completed` | `tpch` | Ghost List 2-way lock-free em shmem (`CXBGhostArray`, `256 KiB`) com boost `usage_count=3` em misses `context=normal` (`strategy==NULL`) | `buffer_ghost_list_size_factor=2`, `buffer_ghost_list_boost=3` (`exp/opt1a-ghost-list`, `ff4ef465a6`) | 0.17530 | 0.17279 | -1.43% | 60.79% / 60.71% | 4.145.769 / 4.129.702 (-0.39%) | 293.032 / 296.708 (+1.25%) | Concluído | Descartado | 5 rodadas intercaladas (3×5433, 2×5432); sinal real vs A/A de 5433 (`-0.48%` reads normais, `+0.12 pp` hit ratio) abaixo do limiar de aceite (`>=1.5%` / `+0.50 pp`) e de ajuste fino (`>=0.5%` / `+0.25 pp`) |
| `EXP-02-PROB-CLOCK` | `cycle_2_completed` | `tpch` | Admissão probatória de heap, prioridade inicial para índices (`RELKIND_INDEX`) e teto estendido de `usage_count` nos 4 bits nativos de `BufferDesc.state` (`strategy==NULL`) | B1: `0/2/12`; B2: `1/3/15` (`exp/prob-clock-admission`, `1c396008c9`) | 0.16990 | 0.16800 | -1.15% | 60.79% / 60.69% | 4.139.561 / 4.133.423 (-0.15%) | 304.073 / 305.728 (+0.54%) | Concluído | Descartado | B1 (`0/2/12`, 5 rodadas): idx `-29.29%` (`-84.2k`), mas heap `+70.1k` -> reads `-0.36%` DiD / HR `+0.1068 pp` DiD. B2 (`1/3/15`, 3 rodadas): idx `-12.89%`, heap `+42.1k` -> reads `+0.24%` DiD / HR `-0.0345 pp` DiD. Branch arquivada sem merge. |
| `EXP-03-INDEX-AIO-PREFETCH` | `cycle_3_completed` | `tpch` | Prefetch assíncrono via `ReadStream` (`READ_STREAM_USE_BATCHING`) + `io_method=worker` em `IndexFetchHeapData` via look-ahead em `BTScanOpaqueData->currPos.items[]` | `index_scan_read_stream_prefetch=on`, `index_scan_prefetch_min_blocks=2` (`PG19_NEW`, `29253e7750`) | 0.1732 | 0.2933 | **+69.33%** | 60.78% / 58.34% | 4.148.129 / 3.952.433 (**-4.72%**) | 296.572 / 136.021 (**-54.14%**) | Concluído | **Campeão** | 5 rodadas intercaladas (3×5433 vs 2×5432); duração `127.00 -> 75.00 s` (`-40.94%`), `p95 -54.96%`, `read_bytes +0.43%` (`+0.13%` DiD), `Q7 -75.70%`, `Q21 -70.03%`, `Q18 -47.29%`. Merge `--ff-only` em `PG19_NEW` (`29253e7750`). |
| `EXP-04-EBRES-SWEEP` | `cycle_4_completed` | `ycsb` (B) | Em `StrategyGetBuffer`, despejar entre N buffers sob o ponteiro o de maior tempo previsto até o próximo acesso (EWMA + histórico pós-evicção) | `buffer_replacement_policy=ebres_sweep`, `ebres_sample_size=8`, `ebres_alpha=0.5`, `ebres_history_factor=1.0`, `ebres_dirty_penalty=2.0` (`412db4cb98`) | 11354 | 10862 | -4.34% | 92.70% / 91.75% | 1.250.837 / 1.370.151 `normal` (+9.54%; +13.25 DiD) | 147.683 / 158.101 `normal` (+7.05%) | Concluído | Descartado | A/A + Fase 2, 5 rodadas cada (3×5433, 2×5432); acerto `-0.96 pp` DiD, p95 `+10.09` DiD, escritas síncronas de backend `+550.9%`. YCSB-A, TPC-C, TPC-H, pgbench e ablações não rodados. Branch arquivada sem merge. |

---

## Diagnóstico da Baseline (Etapa 1 — TPC-H SF=1, Direct I/O)

### Rodadas Limpas A/A (`tpch`, SF=1, `shared_buffers=128MB`, `debug_io_direct=data`)
| Rodada | Porta | Pasta de Resultado | Duração (s) | Throughput (req/s) | Lat. Média (ms) | Lat. p95 (ms) | Hit Ratio | `pg_stat_io` Reads | Volume Lido (GiB) | Read Time (ms) | Evictions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 (piloto) | `5433` | `port_5433/2026-11-29_19-34-03` | 131.00 | 0.16794 | 2984.6 | 11508.5 | 60.58% | 4.151.996 | 41.89 | 305.901 | 4.664.684 |
| R2 (A/A) | `5432` | `port_5432/2026-11-29_19-38-44` | 129.00 | 0.17054 | 2917.7 | 11241.1 | 60.79% | 4.155.286 | 41.78 | 301.780 | 4.571.147 |
| R3 (A/A) | `5433` | `port_5433/2026-11-29_19-46-15` | 143.00 | 0.15385 | 3336.7 | 11321.5 | 60.59% | 4.143.844 | 41.89 | 339.203 | 4.664.703 |
| R4 (A/A) | `5432` | `port_5432/2026-11-29_19-48-43` | 134.00 | 0.16418 | 3075.7 | 11976.2 | 60.79% | 4.155.177 | 41.77 | 314.905 | 4.570.418 |
| R5 (A/A) | `5433` | `port_5433/2026-11-29_19-51-02` | 134.00 | 0.16418 | 3056.3 | 11750.0 | 60.59% | 4.148.684 | 41.90 | 311.308 | 4.665.144 |

- **Variância A/A (`5433` vs `5432`)**: Throughput `-3.21%`, Hit Ratio `-0.20 pp`, I/O Reads `-0.17%`, Read Time `+3.39%`, Evictions `+2.06%`.
- **Breakdown médio de `pg_stat_io` por contexto**:
  - **`normal` (`5432` / `5433`)**: `4.076.835` / `4.075.733` reads (`34.93` / `35.65 GiB`), `303.947` / `314.898 ms` read_time, `4.562.805` / `4.657.056` evictions.
  - **`bulkread` (`5432` / `5433`)**: `78.396` / `72.442` reads (`6.85` / `6.25 GiB`), `4.395` / `3.906 ms` read_time, `888.724` / `810.085` reuses.
- **Conclusão diagnóstica**: ~98% das leituras e ~98.6% do tempo de I/O ocorrem em contexto `normal`, com ~4.6M de evictions e ~60.6%–60.8% de hit ratio por execução — cenário ideal para medir melhorias reais da `OPT_1` sobre o ruído de ~3% da VPS.
- *Nota de auditoria*: 4 diretórios intermediários sobrepostos durante a transição (`19-40-58`, `19-41-08` em `5433`; `19-43-36`, `19-43-45` em `5432`) foram isolados fora do painel e removidos na limpeza de 01/12.

---

## Diagnóstico EXP-01-OPT1A (Ghost List 2-way lock-free — TPC-H SF=1, Direct I/O)

### Rodadas Oficiais Intercaladas (`tpch`, SF=1, `shared_buffers=128MB`, `debug_io_direct=data`, `factor=2`, `boost=3`)
| Rodada | Porta | Pasta de Resultado | Duração (s) | Throughput (req/s) | Lat. Média (ms) | Lat. p50 (ms) | Lat. p95 (ms) | Hit Ratio | `pg_stat_io` Reads | Volume Lido (GiB) | Read Time (ms) | Evictions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_08-23-39` | 126.00 | 0.17460 | 2877.04 | 961.85 | 10891.89 | 60.71% | 4.132.163 | 41.76 | 293.441 | 4.648.550 |
| R2 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_08-25-50` | 126.00 | 0.17460 | 2839.73 | 1045.66 | 10959.69 | 60.79% | 4.148.306 | 41.77 | 294.279 | 4.570.321 |
| R3 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_08-28-01` | 127.00 | 0.17322 | 2884.42 | 1069.49 | 11183.13 | 60.72% | 4.129.544 | 41.76 | 295.728 | 4.648.975 |
| R4 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_08-30-12` | 125.00 | 0.17600 | 2863.89 | 1092.30 | 11046.29 | 60.79% | 4.143.232 | 41.77 | 291.784 | 4.570.455 |
| R5 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_08-32-22` | 129.00 | 0.17054 | 2910.45 | 1007.30 | 11073.80 | 60.72% | 4.127.400 | 41.76 | 300.953 | 4.648.751 |

- **Comparação `5433` (média 3 rodadas) vs `5432` (média 2 rodadas) nesta bateria**:
  - Throughput: `0.17279` vs `0.17530 req/s` (**`-1.43%`**); Duração média: `127.33` vs `125.50 s` (`+1.46%`).
  - Latência p50: `1012.88` vs `1068.98 ms` (**`-5.25%`**); Média: `2890.63` vs `2851.81 ms` (`+1.36%`); p95: `11049.61` vs `11002.99 ms` (`+0.42%`).
  - Hit Ratio: `60.7127%` vs `60.7933%` (**`-0.0806 pp`**).
  - `pg_stat_io` Total Reads: `4.129.702` vs `4.145.769` (**`-0.39%`**, `-16.067` leituras); Volume lido: `41.76` vs `41.77 GiB`; Read Time: `296.708` vs `293.032 ms` (**`+1.25%`**).
- **Efeito real (diferença-das-diferenças) contra o A/A da própria `5433` (`EXP-00-AA`)**:
  - Hit Ratio na `5433`: subiu de `60.59%` para `60.71%` (**`+0.12 pp`**).
  - `pg_stat_io` Normal Reads na `5433`: caiu de `4.075.733` para `4.056.062` (**`-0.48%`**, `-19.671` leituras); Normal Evictions caiu de `4.657.056` para `4.640.100` (`-0.36%`, `-16.956`); Volume lido total caiu `0.13 GiB` (`41.89` -> `41.76 GiB`).
- **Decisão: Descartado** segundo os critérios pré-registrados em `EXP-01-OPT1A.md` (exigia `Reads <= -1.5%` e `Hit Ratio >= +0.50 pp` para aceite, ou `Reads <= -0.5%` / `Hit Ratio >= +0.25 pp` para ajuste fino).
  - A branch `exp/opt1a-ghost-list` (`ff4ef465a6`) permanece arquivada em `ggustavo/postgres` (sem merge em `PG19_NEW`), as GUCs foram desativadas em `benchmark_pg_new.conf` e a baseline `EXP-00-AA` permanece campeã.
- **Diagnóstico científico para o próximo ciclo**: no TPC-H SF=1 (`~1.6 GiB`) com `shared_buffers=128MB`, o pool sofre `~283` giros completos por rodada; a maior parte das distâncias de reuso ultrapassa a janela fantasma de `2 × NBuffers` (`256 MB`), e scans de tabelas médias (`< NBuffers/4`) continuam escapando do `BAS_BULKREAD` e dominando `context=normal` (`98.1%` dos reads). Próximos candidatos: admissão consciente de scan (`OPT_1b` / `OPT_1c`), S3-FIFO ou validação complementar em cargas OLTP com maior localidade (`ycsb` / `tpcc`).

---

## Diagnóstico EXP-02-PROB-CLOCK (Admissão Probatória + Prioridade de Índices + `usage_count` Estendido — TPC-H SF=1, Direct I/O)

- **Branch & Commit**: `exp/prob-clock-admission` (`1c396008c9`, a partir de `f8d8ce3e23` — 4 arquivos, `+74/-13` linhas, zero código da Ghost List e zero memória compartilhada adicional).
- **Mecanismo**: dentro dos 4 bits já existentes de `usage_count` em `uint64 BufferDesc.state` (`BUF_USAGECOUNT_BITS=4`, faixa `0..15`), aplicou em `strategy==NULL` (`IOCONTEXT_NORMAL`): (1) `buffer_clock_heap_init_usage` diferenciando páginas heap na admissão (`BufferAlloc`), (2) `buffer_clock_index_init_usage` protegendo páginas `RELKIND_INDEX` (`PinBufferForBlock`), e (3) `buffer_clock_max_usage_count` elevando o teto de `PinBuffer()`, além da expansão segura dos arrays em `contrib/pg_buffercache/pg_buffercache_pages.c`.

### Bateria 1 (`0/2/12`: `heap_init=0`, `index_init=2`, `max_usage=12`, 5 rodadas intercaladas)
| Rodada | Porta | Pasta de Resultado | Duração (s) | Throughput (req/s) | Lat. Média (ms) | Lat. p50 (ms) | Lat. p95 (ms) | Hit Ratio | `pg_stat_io` Reads | Volume Lido (GiB) | Read Time (ms) | Hits | Evictions | Reuses |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_15-06-34` | 129.00 | 0.1705 | 2920.06 | 1047.33 | 11458.98 | 60.69% | 4.137.055 | 41.79 | 301.481,68 | 8.462.719 | 4.650.820 | 809.971 |
| R2 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_15-08-48` | 131.00 | 0.1679 | 2972.39 | 1139.29 | 11725.93 | 60.79% | 4.141.008 | 41.77 | 308.181,39 | 8.495.065 | 4.570.243 | 888.700 |
| R3 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_15-11-03` | 132.00 | 0.1667 | 2983.22 | 1043.54 | 11589.36 | 60.70% | 4.134.849 | 41.78 | 308.342,12 | 8.462.718 | 4.650.699 | 809.960 |
| R4 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_15-13-20` | 128.00 | 0.1719 | 2873.06 | 1102.31 | 11449.12 | 60.79% | 4.138.113 | 41.77 | 299.963,98 | 8.495.513 | 4.570.261 | 888.736 |
| R5 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_15-15-32` | 132.00 | 0.1667 | 2972.37 | 1018.86 | 11122.85 | 60.69% | 4.128.366 | 41.79 | 307.360,33 | 8.462.728 | 4.650.764 | 809.961 |

- **Consolidado Bateria 1 (`5433` 3× vs `5432` 2×)**:
  - Throughput: `0.1680` vs `0.1699 req/s` (`-1.15%`); Duração: `131.00` vs `129.50 s` (`+1.16%`).
  - Latências: Avg `2958.55` vs `2922.73 ms` (`+1.23%`), **p50 `1036.57` vs `1120.80 ms` (`-7.52%`)**, p95 `11390.73` vs `11587.53 ms` (`-1.70%`).
  - Hit Ratio: `60.6944%` vs `60.7925%` (`-0.0982 pp`); Reads totais: `4.133.423,3` vs `4.139.560,5` (`-0.15%`; `normal`: `4.061.176,0` vs `4.061.113,5`, `+0.00%`; `bulkread`: `72.247,3` vs `78.447,0`, `-7.90%`); Read Time: `305.728,04` vs `304.072,68 ms` (`+0.54%`); Index Reads: `203.224,7` vs `287.406,5` (**`-29.29%`**, `Idx Hit% 94.56%` vs `92.37%`).
- **Efeito real DiD (`5433 B1` vs `5433 EXP-00-AA`)**: Hit Ratio `+0.1068 pp`, Total Reads `-14.751` (`-0.36%`), Normal Reads `-14.557` (`-0.36%`), Volume `-0.11 GiB` (`-0.26%`), Read Time `-13.076 ms` (`-4.10%`), Throughput `+3.69%`. Como `idx_blks_read` caiu fortemente (`-29.29%`) mas `heap_blks_read` subiu (`+70.067`), acionou-se o ajuste fino via GUC (`1/3/15`) previsto na Seção 7.2 do plano.

### Bateria 2 — Ajuste Fino via GUC (`1/3/15`: `heap_init=1`, `index_init=3`, `max_usage=15`, 3 rodadas intercaladas)
| Rodada | Porta | Pasta de Resultado | Duração (s) | Throughput (req/s) | Lat. Média (ms) | Lat. p50 (ms) | Lat. p95 (ms) | Hit Ratio | `pg_stat_io` Reads | Volume Lido (GiB) | Read Time (ms) | Hits | Evictions | Reuses |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| T1 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_15-24-28` | 128.00 | 0.17187 | 2888.23 | 1102.05 | 11145.61 | 60.5532% | 4.164.515 | 41.93 | 298.147,39 | 8.443.052 | 4.670.032 | 810.107 |
| T2 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_15-26-41` | 129.00 | 0.17054 | 2905.70 | 1091.43 | 11201.20 | 60.7924% | 4.136.192 | 41.77 | 302.342,78 | 8.495.052 | 4.570.425 | 888.675 |
| T3 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_15-28-54` | 129.00 | 0.17054 | 2920.92 | 1110.05 | 11231.27 | 60.5530% | 4.151.915 | 41.93 | 301.827,44 | 8.443.005 | 4.669.926 | 810.098 |

- **Consolidado Bateria 2 (`5433` 2× vs `5432 T2`)**:
  - Throughput: `0.17121` vs `0.17054 req/s` (`+0.39%`; vs média `3×5432` do ciclo: `+0.64%`); Duração: `128.50` vs `129.00 s` (`-0.39%`).
  - Latências: Avg `2904.58` vs `2905.70 ms` (`-0.04%`), p50 `1106.05` vs `1091.43 ms` (`+1.34%`), p95 `11188.44` vs `11201.20 ms` (`-0.11%`).
  - Hit Ratio: `60.5531%` vs `60.7924%` (`-0.2393 pp`); Reads totais: `4.158.215,0` vs `4.136.192,0` (`+0.53%`; `normal`: `4.085.579,0` vs `4.058.135,0`, `+0.68%`; `bulkread`: `72.636,0` vs `78.057,0`, `-6.94%`); Volume: `41.93` vs `41.77 GiB` (`+0.38%`); Read Time: `299.987,41` vs `302.342,78 ms` (`-0.78%`); Hits: `8.443.028,5` vs `8.495.052,0` (`-0.61%`); Evictions: `4.669.979,0` vs `4.570.425,0` (`+2.18%`); Reuses: `810.102,5` vs `888.675,0` (`-8.84%`); Index Reads (`pg_statio_user_indexes`): `250.522,5` vs `287.583,0` (`-12.89%`, `Idx Hit% 93.29%` vs `92.37%`, `+0.92 pp`).
- **Efeito real DiD (`5433 B2` vs `5433 EXP-00-AA`)**: Hit Ratio `-0.0345 pp`, Total Reads `+10.040` (`+0.24%`), Normal Reads `+9.846` (`+0.24%`), Volume `+0.04 GiB` (`+0.09%`), Read Time `-18.817 ms` (`-5.90%`), Throughput `+5.69%`, Evictions `+5.135` (`+0.11%`).

### Análise Forense por Tabela e Índice (`pg_statio_user_tables` — `5433` vs A/A) e Queries (`raw.csv`)
| Tabela | `AA_5433` Heap / Idx | `B1 (0/2/12)` Heap / Idx (Delta DiD) | `B2 (1/3/15)` Heap / Idx (Delta DiD) |
|---|---|---|---|
| `lineitem` | `4.049.113` / `247.377` | `4.066.385` (**+17.272 / +0.4%**) / `176.373` (**-71.005 / -28.7%**) | `4.055.884` (**+6.771 / +0.2%**) / `217.209` (**-30.168 / -12.2%**) |
| `orders` | `929.006` / `29.432` | `970.515` (**+41.510 / +4.5%**) / `17.047` (**-12.385 / -42.1%**) | `956.720` (**+27.714 / +3.0%**) / `23.382` (**-6.050 / -20.6%**) |
| `partsupp` | `98.865` / `8.960` | `111.183` (**+12.318 / +12.5%**) / `8.671` (`-289` / `-3.2%`) | `106.152` (**+7.288 / +7.4%**) / `8.792` (`-168` / `-1.9%`) |
| `part` | `63.852` / `61` | `63.303` (`-549` / `-0.9%`) / `52` (`-9` / `-14.8%`) | `63.811` (`-41` / `-0.1%`) / `57` (`-4` / `-6.6%`) |
| `customer` | `55.301` / `902` | `55.046` (`-255` / `-0.5%`) / `886` (`-16` / `-1.8%`) | `55.727` (`+426` / `+0.8%`) / `886` (`-16` / `-1.8%`) |
| `supplier` | `4.998` / `198` | `4.767` (`-230` / `-4.6%`) / `166` (`-32` / `-16.2%`) | `4.921` (`-77` / `-1.5%`) / `166` (`-32` / `-16.2%`) |
| **Total (6 tabelas)** | `5.201.134` / `286.930` | **`5.271.200` (+70.067)** / **`203.195` (-83.735)** *(líq. `-13.669`)* | **`5.243.214` (+42.081)** / **`250.492` (-36.438)** *(líq. `+5.643`)* |

- **Principais shifts por query vs `3×5432` do ciclo**: `Q10`: `1244.9ms -> B1 1117.3ms (-10.3%) / B2 1175.8ms (-5.6%)`; `Q8`: `1146.2ms -> B1 1064.4ms (-7.1%) / B2 1106.0ms (-3.5%)`; `Q11`: `302.2ms -> B1 419.6ms (+38.8%) / B2 306.8ms (+1.5%)`; `Q12`: `604.2ms -> B1 660.9ms (+9.4%) / B2 666.7ms (+10.3%)`; `Q2`: `1111.0ms -> B1 1059.4ms (-4.6%) / B2 1194.1ms (+7.5%)`; `Q13`: `693.9ms -> B1 685.4ms (-1.2%) / B2 659.1ms (-5.0%)`.

- **Decisão: Descartado** pelos critérios pré-registrados na Seção 7 de `EXP-02-PROB-CLOCK.md` (`Reads <= -2.0%` e `Hit Ratio >= +0.80 pp` DiD para aceite; `Reads > -0.8%` DiD e `Hit Ratio < +0.35 pp` DiD para descarte). Em ambas as configurações (`0/2/12`: `-0.36%` reads DiD / `+0.1068 pp` HR DiD; `1/3/15`: `+0.24%` reads DiD / `-0.0345 pp` HR DiD), proteger páginas de índice ou páginas quentes dentro de `128 MB` desloca páginas de `orders`, `partsupp` e `lineitem` em jogo de soma quase zero.
  - A branch `exp/prob-clock-admission` (`1c396008c9`) permanece arquivada em `ggustavo/postgres` (sem merge em `PG19_NEW`), `benchmark_pg_new.conf` retornou aos padrões (`1/1/5`) e `EXP-00-AA` (`f8d8ce3e23`) segue como baseline campeã.
- **Diagnóstico científico para o Ciclo #3**: dois experimentos independentes (`EXP-01-OPT1A` com Ghost List e `EXP-02-PROB-CLOCK` com admissão probatória, prioridade de índices e `usage_count=15`) demonstraram que a política de substituição Clock em `128 MB` sofre de um **gargalo rígido de capacidade** no TPC-H SF=1 (`~1,6 GiB` de conjunto ativo), com teto `< 0,5%` em total reads. O ganho expressivo disponível está em atacar **latência e amplificação de I/O em *index scans* (`~3,5M` random reads de `lineitem`, `read_time` e `heapam_indexscan.c` via `read_stream` / prefetch AIO)** e/ou avaliar políticas de admissão/substituição em workloads OLTP com skew real (`ycsb` / `tpcc`).

---

## Diagnóstico EXP-03-INDEX-AIO-PREFETCH (Prefetch Assíncrono via `ReadStream` + AIO em B-Tree Index Scans — TPC-H SF=1, Direct I/O)

- **Branch & Commit**: `exp/index-aio-prefetch` promovida por `--ff-only` para `PG19_NEW` no commit **`29253e77502ee8a33c1ff84b0d9b83902deacec5`** (a partir da campeã anterior `f8d8ce3e23`; `9` arquivos alterados, `+311/-7` linhas; `read_stream.c` intocado; zero código descartado de `EXP-01` ou `EXP-02`).
- **Mecanismo e Proteções Aplicadas**: acoplou `ReadStream` nativo (`READ_STREAM_DEFAULT | READ_STREAM_USE_BATCHING`, `io_method=worker`, `effective_io_concurrency=16`, `io_combine_limit=16`, `io_max_workers=8`) em `IndexFetchHeapData` para realizar *look-ahead* somente leitura sobre `BTScanOpaqueData->currPos.items[]` (controlado pelo contador monotônico `currPosGen` e `read_stream_pause()`/`read_stream_resume()` entre páginas folha), ativado quando a folha corrente possui `>= index_scan_prefetch_min_blocks` (`2`) blocos distintos de heap. Incluiu as 4 proteções de auditoria: inicialização explícita `so->currPosGen = 0` em `btbeginscan()`, rastreamento exato `xs_stream_pending` para `read_stream_reset()` seguro, alocação do stream em `xs_mcxt` (fora de contextos per-tuple) e guardas defensivos em direção inválida/toggle dinâmico da GUC.
- **Validação Pré-Benchmark (`PG-Dev`)**: `0` warnings; GUCs default `off`/`2` e rejeição `0`/`65`; toggle dinâmico `SET index_scan_read_stream_prefetch=off` em cursor `SCROLL`/`FETCH BACKWARD`; edge cases (`BackwardScanDirection`, `MergeJoin` com `markpos`/`restrpos` e duplicatas, `IN (...)`, `EXISTS`/`LIMIT`); paridade SQL `100%` idêntica entre `5432` e `5433` em `Q1, Q3, Q5, Q7, Q9, Q18, Q20, Q21` (`0` diffs em `581` linhas); equivalência GUC `off` (`2026-11-30_19-14-24`: reads `4.148.317`, HR `60.61%`, `read_time 301.32s`, `0.17054 req/s`) vs smoke `on` (`2026-11-30_19-13-05`: `0.29333 req/s`, `+72.0%`, `read_time 136.85s`, `-54.6%`); logs sem `FATAL`/`PANIC`/`ASSERT`/`buffer refcount leak`.

### Rodadas Oficiais Intercaladas (`tpch` SF=1, `index_scan_read_stream_prefetch=on`, `index_scan_prefetch_min_blocks=2`)
| Rodada | Porta | Pasta de Resultado | Duração (s) | Throughput (req/s) | Lat. Média (ms) | Lat. p50 (ms) | Lat. p95 (ms) | Hit Ratio | `pg_stat_io` Reads | Volume Lido (GiB) | Read Time (ms) | Hits | Evictions | Reuses |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_19-19-23` | 75.00 | 0.2933 | 1672.59 | 971.38 | 4910.29 | 58.31% | 3.949.642 | 41.95 | 136.210,75 | 8.134.119 | 4.671.861 | 810.090 |
| R2 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_19-20-47` | 127.00 | 0.1732 | 2865.55 | 1092.20 | 10848.44 | 60.78% | 4.143.057 | 41.77 | 296.311,70 | 8.491.712 | 4.570.040 | 888.616 |
| R3 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_19-23-03` | 75.00 | 0.2933 | 1692.92 | 1008.01 | 5062.14 | 58.44% | 3.952.887 | 41.95 | 136.475,62 | 8.152.688 | 4.672.070 | 809.921 |
| R4 (`5432 BASE`) | `5432` | `port_5432/2026-11-30_19-24-47` | 127.00 | 0.1732 | 2881.70 | 1048.85 | 11426.13 | 60.78% | 4.153.201 | 41.77 | 296.832,59 | 8.491.442 | 4.570.096 | 888.555 |
| R5 (`5433 NEW`) | `5433` | `port_5433/2026-11-30_19-27-04` | 75.00 | 0.2933 | 1691.99 | 1018.52 | 5077.00 | 58.27% | 3.954.770 | 41.95 | 135.375,74 | 8.128.859 | 4.672.180 | 810.074 |

- **Consolidado Oficial (`5433` 3× vs `5432` 2× | e DiD vs `5433 EXP-00-AA`)**:
  - **Duração**: `75.00 s` vs `127.00 s` (**`-40.94%`** vs `5432`; **`-44.85%`** DiD vs `136.00 s` A/A).
  - **Throughput**: `0.2933` vs `0.1732 req/s` (**`+69.33%`** vs `5432`; **`+81.08%`** DiD vs `0.1620` A/A).
  - **Latências**: Média `1685.84` vs `2873.62 ms` (**`-41.33%`**), p50 `999.30` vs `1070.52 ms` (**`-6.65%`**), **p95 `5016.47` vs `11137.29 ms` (`-54.96%`)**.
  - **`pg_stat_io` Total Reads**: `3.952.433` vs `4.148.129` (**`-4.72%`** vs `5432` e **`-4.72%`** DiD), com `normal` caindo `4.069.314 -> 3.879.920` (**`-4.65%`** vs `5432`, **`-4.80%`** DiD) e `bulkread` em `72.513` vs `78.815` (`-8.00%`).
  - **`pg_stat_io` Volume Lido (`read_bytes`)**: `41.95` vs `41.77 GiB` (**`+0.43%`** vs `5432`; apenas **`+0.13%`** DiD vs `41.89 GiB` A/A, `+7.202` blocos físicos em `normal`), sem amplificação patológica de I/O.
  - **`pg_stat_io` Read Time**: `136.020,70 ms` vs `296.572,14 ms` (**`-54.14%`** vs `5432`; **`-57.33%`** DiD vs `318.804 ms` A/A). No contexto `normal`, o tempo caiu `291.973 -> 131.925 ms` (**`-54.82%`**), a média por I/O caiu de `71,7 µs` para `34,0 µs`, a combinação subiu de `1,125` para `1,206` blocos/I/O e a banda efetiva mais que dobrou de `0,120 GiB/s` para **`0,271 GiB/s`** (`client backend` `-53.43%` e `background worker` `-55.47%` em `read_time` na comparação `R1` vs `R2`).
  - **Hit Ratio (`pg_stat_database`)**: `58.3367%` vs `60.7808%` (`-2.4440 pp`), embora o total de acessos lógicos (`blks_read + blks_hit`: `13.945.409` vs `13.962.862`) e o volume físico lido (`+0.13%` DiD) tenham permanecido praticamente constantes — reflexo de deslocamento contábil entre `heap_blks_hit` e `heap_blks_read` em `lineitem` (`4.041.954 -> 4.367.477` `heap_read`, `4.131.098 -> 3.808.547` `heap_hit`), enquanto índices ficaram estáveis (`287.361 -> 287.216` `idx_read`, `92.37% -> 92.31%`).

### Impacto por Query (`raw.csv`, `5432` vs `5433`)
- **Principais ganhos**: **`Q7`**: `20.645,87 -> 5.016,47 ms` (**`-75.70%`**); **`Q21`**: `11.137,29 -> 3.337,41 ms` (**`-70.03%`**); **`Q18`**: `8.139,06 -> 4.290,48 ms` (**`-47.29%`**); **`Q2`**: `1.070,52 -> 821,27 ms` (`-23.28%`); **`Q20`**: `2.937,64 -> 2.278,51 ms` (`-22.44%`); **`Q11`**: `295,34 -> 238,74 ms` (`-19.16%`); **`Q19`**: `185,48 -> 163,25 ms` (`-11.98%`); **`Q22`**: `77,10 -> 71,29 ms` (`-7.54%`); **`Q8`**: `1.136,44 -> 1.065,69 ms` (`-6.23%`).
- **Regressões localizadas a investigar no Ciclo #4**: **`Q9`**: `4.037,15 -> 5.442,01 ms` (`+34.80%`); **`Q5`**: `3.088,90 -> 3.648,64 ms` (`+18.12%`); **`Q12`**: `594,27 -> 675,71 ms` (`+13.71%`); **`Q4`**: `901,50 -> 999,30 ms` (`+10.85%`).

- **Decisão: NOVO CAMPEÃO (`EXP-03-INDEX-AIO-PREFETCH`)** — superou com larga folga todos os critérios da Seção 7.3 de `EXP-03-INDEX-AIO-PREFETCH.md` (meta `Throughput >= +5.0%` -> alcançou **`+69.33%`**; meta `read_time <= -8.0%` -> alcançou **`-54.14%`** vs `5432` / **`-57.33%`** DiD; meta `read_bytes <= +2.0%` -> manteve **`+0.43%`** vs `5432` / **`+0.13%`** DiD).
  - A branch `exp/index-aio-prefetch` foi promovida por `--ff-only` em `PG19_NEW` (`29253e7750`) e enviada para `ggustavo/postgres`, com `benchmark_pg_new.conf` ativo (`index_scan_read_stream_prefetch=on`, `index_scan_prefetch_min_blocks=2`). `PG19_BASE` (`5432`) permanece intocada em `f8d8ce3e23`.
- **Diagnóstico científico para o Ciclo #4**: (1) investigar e mitigar as regressões localizadas (`Q9`, `Q5`, `Q12`, `Q4`) avaliando `index_scan_prefetch_min_blocks` (`4`/`8`) vs look-ahead além da página folha atual; (2) comparar `io_method=io_uring` vs `io_method=worker` aproveitando a base `ReadStream` de `EXP-03` para reduzir overhead de despacho de workers em rajadas médias; (3) validar o novo campeão e políticas de buffer em workloads OLTP (`ycsb` / `tpcc`).

---

## Diagnóstico EXP-04-EBRES-SWEEP (Política de substituição preditiva — YCSB-B, Direct I/O)

- **Plano**: `research/plans/EXP-04-EBRES-SWEEP.md`. **Branch**: `exp/ebres-sweep`, commit `412db4cb98` sobre `f8d8ce3e23`, sem merge.
- **Corretude (PG-Dev)**: `make check` 243/243 e isolation 141/141 em `clock` e `ebres_sweep` (build com asserts, cópia separada); TPC-H Q1–Q22 idênticas à 5432; shmem com `clock` igual à base e +512 KiB com `ebres_sweep`. Não verificado: testes TAP.
- **Carga**: YCSB `scalefactor=1000` (1154 MB) e TPC-C 10 armazéns (1040 MB) nas duas portas, com templates `<workload>_clean`. Execução YCSB-B: `skewFactor=0.99`, pesos `95,0,0,5,0,0`, 4 terminais, warmup 60 s, 300 s, rate ilimitado (XML em `benchbase-postgres/`, fora do Git). `pg_stat_io` inclui o aquecimento.

### Rodadas oficiais (A/A = P1 com `clock` na 5433; P2 = `ebres_sweep`)

| Fase | Rodada | Porta | Pasta | Throughput | p95 (ms) | Hit % | Reads normal | Read time ms | Escritas backend | bgwriter clean | idx_blks_read |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P1 | 1 | 5433 | `ycsb/port_5433/2026-12-01_01-57-19` | 11504.3 | 1.183 | 92.651 | 1302936 | 149145 | 21598 | 141292 | 97848 |
| P1 | 1 | 5432 | `ycsb/port_5432/2026-12-01_02-03-42` | 11492.7 | 1.176 | 92.641 | 1350115 | 151293 | 22044 | 146143 | 101012 |
| P1 | 2 | 5433 | `ycsb/port_5433/2026-12-01_02-10-30` | 11578.1 | 1.162 | 92.666 | 1277173 | 145181 | 22020 | 137485 | 96221 |
| P1 | 2 | 5432 | `ycsb/port_5432/2026-12-01_02-17-13` | 11119.6 | 1.177 | 92.657 | 1301300 | 146506 | 19832 | 143425 | 97873 |
| P1 | 3 | 5433 | `ycsb/port_5433/2026-12-01_02-23-40` | 11440.5 | 1.183 | 92.668 | 1249422 | 144982 | 18196 | 138015 | 94240 |
| P2 | 1 | 5433 | `ycsb/port_5433/2026-12-01_02-30-23` | 11113.6 | 1.290 | 91.754 | 1362043 | 158620 | 116627 | 94757 | 150636 |
| P2 | 1 | 5432 | `ycsb/port_5432/2026-12-01_02-37-04` | 11154.3 | 1.189 | 92.705 | 1244256 | 150535 | 18471 | 136483 | 93672 |
| P2 | 2 | 5433 | `ycsb/port_5433/2026-12-01_02-43-29` | 10814.4 | 1.309 | 91.740 | 1348343 | 153523 | 113610 | 94981 | 149503 |
| P2 | 2 | 5432 | `ycsb/port_5432/2026-12-01_02-49-55` | 11553.4 | 1.170 | 92.695 | 1257417 | 144831 | 16905 | 139823 | 94143 |
| P2 | 3 | 5433 | `ycsb/port_5433/2026-12-01_02-56-37` | 10656.8 | 1.295 | 91.751 | 1400067 | 162160 | 115178 | 101229 | 153923 |

### Consolidado (médias; DiD = delta P2 menos delta A/A)

| Métrica | A/A 5433 | A/A 5432 | P2 5433 | P2 5432 | P2 vs 5432 | DiD |
|---|---|---|---|---|---|---|
| Throughput (req/s) | 11508 | 11306 | 10862 | 11354 | -4.34% | -6.12 |
| Latência média (ms) | 0.347 | 0.353 | 0.367 | 0.352 | +4.50% | +6.16 |
| p95 (ms) | 1.176 | 1.177 | 1.298 | 1.180 | +10.05% | +10.09 |
| Hit ratio (%) | 92.66 | 92.65 | 91.75 | 92.70 | -0.95 pp | -0.96 pp |
| Reads `normal` | 1.276.510 | 1.325.708 | 1.370.151 | 1.250.837 | +9.54% | +13.25 |
| Reads `normal` por transação | 0.369 | 0.390 | 0.420 | 0.367 | +14.47% | +19.65 |
| Read time `normal` (ms) | 146440 | 148900 | 158100 | 147683 | +7.05% | +8.71 |
| Escritas de backend `normal` | 20605 | 20938 | 115138 | 17688 | +550.9% | +552.5 |
| bgwriter `buffers_clean` | 138930 | 144780 | 96989 | 138153 | -29.8% | -25.8 |
| bgwriter `maxwritten_clean` | 1249 | 1333 | 145 | 1254 | -88.5% | -82.2 |
| `idx_blks_read` | 96103 | 99442 | 151354 | 93908 | +61.2% | +64.5 |
| `heap_blks_read` | 1.206.500 | 1.252.300 | 1.244.700 | 1.183.000 | +5.2% | +8.9 |
| CPU user (%) | 28.95 | 29.93 | 28.04 | 29.00 | -3.3% | -0.06 |

- **Parâmetros**: coletados em cada rodada; entre as portas só diferem as GUCs da política. Zero `PANIC`/`FATAL`/`TRAP`/leak nos logs do dia.
- **Ruído**: `σ_AA` de reads `normal` = 2,28% (limiar de aceite sobe de -5% para cerca de -6,8%). A A/A mostrou -3,71% em reads `normal` sem mudança de política (não investigado) e a própria base variou entre fases. Como o teste tem duração fixa, reads por transação foi calculado como métrica auxiliar. O acerto é a métrica mais estável.
- **Decisão: Descartado** (Seção 7.3: reads `normal` > -2% e acerto < +0,4 pp). Sem ajuste fino. YCSB-A, TPC-C, TPC-H, pgbench e ablações não foram executados.
- **Sinal prévio (não é benchmark)**: sanidade do PG-Dev, só leitura, zipf 1.01, 32 MB: `ebres_sweep` +8,4% de leituras.
- **Achado por leitura de código (efeito não medido isoladamente)**: em `EbresGetVictim` (`freelist.c`), o maior `score` é despejado e `score *= ebres_dirty_penalty` para páginas sujas; com 2.0, páginas sujas são **preferidas** como vítimas, o oposto do custo assimétrico do EBRES. O código segue o pseudocódigo do plano (§3.4). É consistente com o aumento das escritas síncronas, mas não explica a piora no teste só de leitura, logo deve haver outra causa.
- **Próximos passos sugeridos**: (1) Pesquisador revisar o sinal da penalidade; (2) isolar com `ebres_dirty_penalty=1` (SIGHUP, sem recompilar); (3) investigar a alta de leituras de índice e o caso só de leitura; (4) a ablação `ebres_sample_size=1` fica confundida porque o bgwriter quase para; (5) comparar leituras por transação em testes de duração fixa.

---

## Diagnóstico EXP-05-EBRES-HORIZON (evidência de reuso com horizonte de Little — YCSB-B, Direct I/O)

- **Plano**: `research/plans/EXP-05-EBRES-HORIZON.md`. **Branch**: `exp/ebres-horizon`, commit `a52b64bf03` sobre `412db4cb98`, sem merge.
- **Versões**: `aa_calib_2026_12_01_04_54` (`f8d8ce3e23`, igual à base), `ebreshz_2026_12_01_05_47` (`ebres_horizon`, `horizon_factor=1`, `sample_size=8`, `alpha=0.5`, `history_factor=1`, `dirty_penalty=1`), `ebresa1_2026_12_01_05_49` (ablação A1: `412db4cb98`, `ebres_sweep`, mesmos valores, `dirty_penalty=1`).
- **Corretude (PG-Dev)**: 0 warnings; `make check` 243/243, isolation 141/141, `pg_buffercache`, `pg_prewarm` e `amcheck` em horizon, horizon extremo, sweep e clock; 11 estresses sem PANIC/TRAP/leak; TPC-H Q1–Q22 idênticas à base; shmem com `clock` igual à base. **Falhou**: com `ebres_sample_size=1`, `buffers_clean` = 0 no YCSB-B (a correção D3 do plano não tem efeito, pois a expulsão zera o `usage_count` do escolhido). Evidências em `research/evidence/EXP-05-EBRES-HORIZON/`.
- **Execução (Bench-Ops)**: 12 rodadas sequenciais em 3 blocos alternados, base compartilhada (3 rodadas; o plano pedia 2 por comparação); YCSB-B `scalefactor=1000`, Zipf 0,99, `95,0,0,5,0,0`, 4 terminais, `SERIALIZABLE`, 60 s + 300 s; `ycsb` restaurado do template em cada rodada.

| Rodada | Alvo | Pasta (`results/`) | Req/s | p95 (ms) | Hit % | Reads normal | Reads/tx | Escritas backend | bgwriter clean | idx_blks_read | heap_blks_read |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | base | `ycsb/base/2026-12-01_05-59-09` | 12949 | 1.156 | 92.572 | 1465023 | 0.377 | 29008 | 154524 | 109649 | 1381493 |
| 2 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_06-05-46` | 11326 | 1.201 | 92.650 | 1314535 | 0.386 | 20089 | 144585 | 98882 | 1241641 |
| 3 | ebreshz | `ycsb/ebreshz_2026_12_01_05_47/2026-12-01_06-12-18` | 10259 | 1.307 | 93.483 | 1051328 | 0.342 | 75232 | 113152 | 56954 | 1020413 |
| 4 | ebresa1 | `ycsb/ebresa1_2026_12_01_05_49/2026-12-01_06-18-40` | 11133 | 1.215 | 91.887 | 1355537 | 0.405 | 63373 | 133032 | 143840 | 1237689 |
| 5 | ebreshz | `ycsb/ebreshz_2026_12_01_05_47/2026-12-01_06-25-04` | 11254 | 1.299 | 93.464 | 1093921 | 0.323 | 78289 | 117580 | 59010 | 1060948 |
| 6 | ebresa1 | `ycsb/ebresa1_2026_12_01_05_49/2026-12-01_06-31-48` | 11329 | 1.197 | 91.870 | 1373221 | 0.403 | 65389 | 133896 | 145526 | 1253669 |
| 7 | base | `ycsb/base/2026-12-01_06-38-41` | 10858 | 1.231 | 92.665 | 1279449 | 0.391 | 15760 | 144867 | 96090 | 1209449 |
| 8 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_06-45-05` | 11749 | 1.184 | 92.629 | 1348879 | 0.381 | 19003 | 150362 | 101194 | 1273663 |
| 9 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_06-51-34` | 11795 | 1.166 | 92.656 | 1300905 | 0.366 | 17134 | 145085 | 97528 | 1229379 |
| 10 | base | `ycsb/base/2026-12-01_06-58-09` | 11593 | 1.172 | 92.656 | 1303495 | 0.375 | 22799 | 140703 | 97916 | 1231643 |
| 11 | ebresa1 | `ycsb/ebresa1_2026_12_01_05_49/2026-12-01_07-04-36` | 9629 | 1.311 | 92.008 | 1170649 | 0.405 | 52115 | 120317 | 124584 | 1072024 |
| 12 | ebreshz | `ycsb/ebreshz_2026_12_01_05_47/2026-12-01_07-11-01` | 11216 | 1.253 | 93.445 | 1105370 | 0.327 | 79786 | 118066 | 59497 | 1071961 |

### Consolidado (médias; DiD = (versão − base) − (A/A − base), relativo à base)

| Métrica | Base | A/A | ebreshz | A1 | A/A vs base | DiD ebreshz | DiD A1 |
|---|---|---|---|---|---|---|---|
| Vazão (req/s) | 11800 | 11623 | 10909 | 10697 | -1.50% | -6.05% | -7.85% |
| Latência média (ms) | 0.340 | 0.343 | 0.366 | 0.375 | +0.98% | +6.87% | +9.32% |
| p50 (ms) | 0.154 | 0.153 | 0.150 | 0.155 | -0.43% | -1.74% | +1.52% |
| p95 (ms) | 1.186 | 1.184 | 1.286 | 1.241 | -0.22% | +8.65% | +4.83% |
| Hit ratio (%) | 92.631 | 92.645 | 93.464 | 91.921 | +0.01 pp | +0.82 pp | -0.72 pp |
| Reads `normal` | 1349322 | 1321440 | 1083540 | 1299802 | -2.07% | -17.63% | -1.60% |
| Reads `normal` por transação | 0.381 | 0.378 | 0.331 | 0.404 | -0.87% | -12.37% | +6.91% |
| Read time `normal` (ms) | 157832 | 154567 | 133635 | 151897 | -2.07% | -13.26% | -1.69% |
| Escritas de backend `normal` | 22522 | 18742 | 77769 | 60292 | -16.78% | +262.08% | +184.49% |
| Write time de backend `normal` (ms) | 2510 | 2047 | 10351 | 7230 | -18.45% | +330.90% | +206.54% |
| bgwriter `buffers_clean` | 146698 | 146677 | 116266 | 129082 | -0.01% | -20.73% | -11.99% |
| Escritas de relação, todos os processos | 170995 | 167172 | 195623 | 191001 | -2.24% | +16.64% | +13.94% |
| Escritas de relação por transação | 0.0483 | 0.0478 | 0.0597 | 0.0594 | -1.05% | +24.64% | +24.07% |
| `idx_blks_read` | 101218 | 99201 | 58487 | 137983 | -1.99% | -40.22% | +38.32% |
| `heap_blks_read` | 1274195 | 1248228 | 1051107 | 1187794 | -2.04% | -15.47% | -4.74% |
| CPU user (%) | 31.10 | 29.68 | 28.42 | 27.68 | -4.58% | -4.06% | -6.43% |
| CPU iowait (%) | 23.04 | 23.99 | 25.72 | 26.51 | +4.13% | +7.48% | +10.95% |

- **Contadores `ebreshz`** (despejos por rodada; probação / com evidência / condenados, classes exclusivas): R3 786.583 / 216.585 / 74.243; R5 818.103 / 224.621 / 77.785; R12 825.774 / 227.650 / 78.667 (cerca de 73% / 20% / 7%).
- **Ruído** (desvio combinado de base e A/A, 3+3 rodadas): vazão 6,6%, p95 2,6%, hit 0,04 pp, reads `normal` 5,5%, reads/tx 2,5%, escritas de backend 23,3%. A vazão da base variou de 10.858 a 12.949 req/s; a queda de vazão de `ebreshz` e A1 não sai do ruído. As três rodadas de `ebreshz` têm p95 acima das seis de base e A/A.
- **Logs**: 58.856 linhas `ERROR`, todas `could not serialize access` (esperadas com `SERIALIZABLE`); 0 `FATAL`, `PANIC` ou `TRAP` na bateria.
- **Decisão: Descartado** (Seção 8): p95 +8,65% (> +5%) e vazão −6,05% (< −3%, dentro do ruído). Escritas de backend +262% também reprovam o aceite (≤ +20%). Passaram no aceite: hit +0,82 pp (≥ +0,50), reads/tx −12,4% (≤ −5%) e `idx_blks_read` −40,2%. Campeão inalterado: base.
- **A1**: `ebres_sweep` com `dirty_penalty=1` continua pior que o CLOCK em hit (−0,72 pp) e reads/tx (+6,9%); pelo critério do plano (Seção 7), isso confirma D2.
- **Limites**: `pg_stat_io` e `pg_stat_database` incluem o aquecimento, e a leitura por transação usa só as transações medidas (aproximada). Causa das escritas síncronas e do p95 não investigada. Não executados: A2–A5, YCSB-A, TPC-C, TPC-H em benchmark, custo de CPU e testes TAP.

---

## Diagnóstico EXP-06-EBRES-CLEANFIRST (preferência por página limpa na janela de evicção — YCSB-B, Direct I/O)

- **Plano**: `research/plans/EXP-06-EBRES-CLEANFIRST.md`. **Branch**: `exp/ebres-cleanfirst`, commit `4f2e83a6b0` sobre `a52b64bf03`, sem merge.
- **Versões**: `ebrescf_2026_12_01_08_24` (`ebres_dirty_defer_limit=4`) e `ebrescf0_2026_12_01_08_26` (mesmo commit, limite 0 = comportamento do `EXP-05`); demais GUCs iguais ao `EXP-05`. A/A: `aa_calib_2026_12_01_04_54`.
- **Corretude (PG-Dev)**: 0 warnings; `make check` 243/243 (também com 2 MB), isolation 141/141, `pg_buffercache`, `pg_prewarm` e `amcheck` com limite 0 e 4; replay determinístico idêntico entre `ebreshz` e `ebrescf0`; estresse tpcb (1 MB, 8 clientes, 5 min, limite 64) com 402.820 transações e sem erro; janelas sujas sem travar; `pg_amcheck` no `ycsb` (build com asserts); TPC-H Q1–Q22 idênticas à base; `ycsb_clean` inalterado. Não verificado: TAP e suítes com `clock`/`sweep` neste commit. Evidências em `research/evidence/EXP-06-EBRES-CLEANFIRST/`.
- **Execução (Bench-Ops)**: 12 rodadas sequenciais em 3 blocos alternados, base compartilhada; mesma carga YCSB-B do `EXP-05`.

| Rodada | Alvo | Pasta (`results/`) | Req/s | p95 (ms) | Hit % | Reads normal | Reads/tx | Escritas backend | Write time ms | bgwriter clean | maxwritten | Checkpointer | idx_blks_read | heap_blks_read |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | base | `ycsb/base/2026-12-01_08-59-58` | 13324 | 1.110 | 92.553 | 1506274 | 0.377 | 31989 | 3512 | 157894 | 1504 | 319 | 112284 | 1420076 |
| 2 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_09-06-22` | 11298 | 1.195 | 92.653 | 1285597 | 0.378 | 19225 | 2284 | 141025 | 1248 | 281 | 96549 | 1215137 |
| 3 | ebrescf | `ycsb/ebrescf_2026_12_01_08_24/2026-12-01_09-12-51` | 11170 | 1.229 | 93.506 | 1078800 | 0.322 | 55991 | 7427 | 130403 | 887 | 72 | 57490 | 1047423 |
| 4 | ebrescf0 | `ycsb/ebrescf0_2026_12_01_08_26/2026-12-01_09-19-22` | 10960 | 1.301 | 93.482 | 1071373 | 0.326 | 77834 | 10267 | 115681 | 341 | 49 | 57575 | 1039928 |
| 5 | ebrescf | `ycsb/ebrescf_2026_12_01_08_24/2026-12-01_09-25-49` | 11456 | 1.254 | 93.470 | 1114463 | 0.324 | 57910 | 7916 | 133505 | 885 | 79 | 59227 | 1081332 |
| 6 | ebrescf0 | `ycsb/ebrescf0_2026_12_01_08_26/2026-12-01_09-32-34` | 10684 | 1.284 | 93.454 | 1102719 | 0.343 | 79141 | 9860 | 118990 | 417 | 49 | 59740 | 1069054 |
| 7 | base | `ycsb/base/2026-12-01_09-39-18` | 11756 | 1.178 | 92.627 | 1357241 | 0.385 | 24832 | 2700 | 145028 | 1272 | 270 | 101581 | 1281750 |
| 8 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_09-45-45` | 11094 | 1.168 | 92.645 | 1298058 | 0.389 | 20682 | 2251 | 142202 | 1267 | 249 | 97136 | 1226977 |
| 9 | aa_calib | `ycsb/aa_calib_2026_12_01_04_54/2026-12-01_09-52-31` | 11329 | 1.184 | 92.662 | 1313519 | 0.386 | 22757 | 2442 | 141525 | 1248 | 263 | 98671 | 1240804 |
| 10 | base | `ycsb/base/2026-12-01_09-58-56` | 11025 | 1.214 | 92.706 | 1208562 | 0.365 | 16695 | 1749 | 134548 | 1170 | 316 | 90725 | 1143939 |
| 11 | ebrescf0 | `ycsb/ebrescf0_2026_12_01_08_26/2026-12-01_10-05-24` | 11314 | 1.258 | 93.443 | 1110054 | 0.327 | 79765 | 9845 | 118834 | 437 | 49 | 60133 | 1076050 |
| 12 | ebrescf | `ycsb/ebrescf_2026_12_01_08_24/2026-12-01_10-11-51` | 11294 | 1.254 | 93.474 | 1099758 | 0.324 | 57291 | 7144 | 133179 | 854 | 66 | 58572 | 1067237 |

### Consolidado (médias; DiD = (versão − base) − (A/A − base), relativo à base; última coluna = comparação direta)

| Métrica | Base | A/A | ebrescf | ebrescf0 | A/A vs base | DiD ebrescf | DiD ebrescf0 | ebrescf vs ebrescf0 | Ruído σ |
|---|---|---|---|---|---|---|---|---|---|
| Vazão (req/s) | 12035 | 11240 | 11307 | 10986 | -6.61% | +0.55% | -2.11% | +2.92% | 6.94% |
| Latência média (ms) | 0.333 | 0.355 | 0.353 | 0.363 | +6.50% | -0.70% | +2.50% | -2.94% | 6.83% |
| p50 (ms) | 0.153 | 0.154 | 0.150 | 0.152 | +0.65% | -2.61% | -1.52% | -1.10% | 0.75% |
| p95 (ms) | 1.167 | 1.182 | 1.246 | 1.281 | +1.28% | +5.43% | +8.45% | -2.76% | 3.30% |
| Hit ratio (%) | 92.628 | 92.653 | 93.483 | 93.460 | +0.02 pp | +0.83 pp | +0.81 pp | +0.02 pp | 0.05 pp |
| Reads `normal` | 1357359 | 1299058 | 1097674 | 1094715 | -4.30% | -14.84% | -15.05% | +0.27% | 7.79% |
| Reads `normal` por transação | 0.376 | 0.384 | 0.323 | 0.332 | +2.32% | -16.29% | -13.97% | -2.62% | 2.12% |
| Read time `normal` (ms) | 156772 | 151927 | 134257 | 133989 | -3.09% | -11.27% | -11.44% | +0.20% | 5.89% |
| Escritas de backend `normal` | 24505 | 20888 | 57064 | 78913 | -14.76% | +147.63% | +236.79% | -27.69% | 22.67% |
| Write time de backend `normal` (ms) | 2654 | 2326 | 7496 | 9991 | -12.37% | +194.82% | +288.85% | -24.98% | 23.67% |
| bgwriter `buffers_clean` | 145823 | 141584 | 132362 | 117835 | -2.91% | -6.32% | -16.29% | +12.33% | 5.68% |
| bgwriter `maxwritten_clean` | 1315 | 1254 | 875 | 398 | -4.64% | -28.81% | -65.08% | +119.75% | 9.22% |
| checkpointer `buffers_written` | 302 | 264 | 72 | 49 | -12.38% | -63.65% | -71.38% | +47.62% | 7.46% |
| Escritas de relação, todos os processos | 172169 | 164242 | 191024 | 198365 | -4.60% | +15.56% | +19.82% | -3.70% | 8.00% |
| Escritas de relação por transação | 0.0476 | 0.0486 | 0.0563 | 0.0602 | +2.02% | +16.05% | +24.24% | -6.48% | 2.24% |
| `idx_blks_read` | 101530 | 97452 | 58430 | 59149 | -4.02% | -38.43% | -37.73% | -1.22% | 7.55% |
| `heap_blks_read` | 1281922 | 1227639 | 1065331 | 1061677 | -4.23% | -12.66% | -12.95% | +0.34% | 7.65% |
| CPU user (%) | 30.33 | 29.67 | 28.98 | 28.45 | -2.18% | -2.27% | -4.02% | +1.86% | 3.76% |
| CPU iowait (%) | 23.43 | 24.51 | 25.02 | 25.33 | +4.60% | +2.17% | +3.52% | -1.26% | 5.28% |

| Rodada | Versão | Probação | Evidência | Condenadas | Despejos limpos | Despejos sujos | Trocas por limpa | Adiamento esgotado |
|---|---|---|---|---|---|---|---|---|
| 3 | ebrescf | 809480 | 219312 | 76503 | 1047821 | 57474 | 36307 | 675 |
| 4 | ebrescf0 | 802441 | 219135 | 76241 | 1018425 | 79392 | 0 | 0 |
| 5 | ebrescf | 834474 | 226713 | 80098 | 1081776 | 59509 | 37835 | 768 |
| 6 | ebrescf0 | 823874 | 227236 | 78272 | 1048681 | 80701 | 0 | 0 |
| 11 | ebrescf0 | 829655 | 227955 | 79208 | 1055452 | 81366 | 0 | 0 |
| 12 | ebrescf | 823738 | 223619 | 79038 | 1067584 | 58811 | 36588 | 733 |

- **Logs**: 59.827 linhas `ERROR`, todas `could not serialize access`; 0 `FATAL`, `PANIC` ou `TRAP` na bateria.
- **Decisão: Descartado** (Seção 7): escritas de backend +147,63% (limite +100%) e p95 +5,43% (limite +5%; σ 3,3%). Passaram no aceite: hit +0,83 pp, reads/tx -16,29%, vazão +0,55% e checkpointer -63,65%. Campeão inalterado: base. Sem ajuste fino e sem ablações.
- **H6 isolada** (`ebrescf` vs `ebrescf0`): escritas de backend -27,69%, write time -24,98%, p95 -2,76% (dentro do ruído), leituras sem diferença relevante (+0,27%). O efeito vai na direção prevista, mas é insuficiente.
- **`EXP-05` repetido** (`ebrescf0`, mesmo comportamento): hit +0,81 pp, reads/tx -13,97%, escritas de backend +236,79%, p95 +8,45%, em linha com +0,82 pp, −12,4%, +262% e +8,7% do ciclo anterior.
- **Limites**: `pg_stat_io` inclui o aquecimento; reads por transação são aproximadas. Causa das escritas síncronas restantes não investigada. Não executados: ablações B1–B4, YCSB-A, TPC-C, TPC-H em benchmark, custo de CPU e TAP.

---

## Diagnóstico EXP-07-EBRES-PREDWRITEBACK (bgwriter guiado pela predição de vítima — triagem YCSB-B)

- **Plano**: `research/plans/EXP-07-EBRES-PREDWRITEBACK.md` (seções 11 e 12 valem para a medição). **Branch**: `exp/ebres-predwb`, commit `3b6f11396f` sobre `4f2e83a6b0`, sem merge.
- **Versões**: `ebrespw_2026_12_01_11_16` (`ebres_bgwriter_mode=predictive`) e `ebrespw0_2026_12_01_11_18` (`clock`, não medida).
- **Protocolo novo (pedidos do usuário durante o ciclo)**: sem rodar base nem A/A; referência fixa de 10 rodadas; triagem de 1 rodada. Assinatura do XML `f38f4063`, 300 s e parâmetros do servidor conferidos na rodada.
- **Corretude (PG-Dev, parcial)**: 0 warnings; `make check` 243/243 e isolation 141/141 nos 3 modos; `pg_buffercache`, `pg_prewarm`, `amcheck`; replay de 1 cliente idêntico entre `ebrescf0`, `ebrespw0` e `ebrespw` com bgwriter desligado; immediate stop durante TPC-C recuperado sem erro (cluster temporário); `data_new` inalterado. Pendente, não pedido após o descarte: estresse `pgbench` 1 MB, paridade TPC-H, smoke TPC-C na `5433`.

Rodada: `results/ycsb/ebrespw_2026_12_01_11_16/2026-12-01_12-06-15`.

| Métrica | Referência (10) | Faixa da referência | Rodada | Diferença | Descarte na triagem | Aceite |
|---|---|---|---|---|---|---|
| Acerto no cache (%) | 92,655 | 92,627 a 92,706 | 93,356 | +0,70 pp | < +0,35 pp | ≥ +0,50 pp |
| Leituras normal por transação | 0,3803 | 0,3654 a 0,3915 | 0,3370 | -11,4% | > +2% | ≤ −5% |
| p95 (ms) | 1,189 | 1,166 a 1,231 | 1,159 | -2,5% | > +9% | ≤ +3% |
| Vazão (req/s) | 11.382 | 10.858 a 11.795 | 13.397 | +17,7% | < −12% | ≥ −3% |
| Escritas de backend | 19.898 | 15.760 a 24.832 | 79.611 | +300,1% | > +125% | ≤ +50% |
| Escritas de relação por transação | 0,0481 | 0,0462 a 0,0497 | 0,0474 | -1,5% | > +24% | ≤ +10% |
| p50 (ms) | 0,153 | 0,152 a 0,155 | 0,151 | -1,6% | — | — |
| Tempo de escrita de backend (ms) | 2.186 | 1.749 a 2.700 | 9.778 | +347,2% | — | — |
| Escritas do bgwriter | 142.993 | 134.548 a 150.362 | 108.730 | -24,0% | — | — |
| bgwriter maxwritten_clean | 1.270 | 1.170 a 1.326 | 18 | -98,6% | — | — |
| Buffers escritos pelo checkpointer | 285 | 247 a 328 | 530 | +85,7% | — | — |
| Leituras normal (total) | 1.301.024 | 1.208.562 a 1.357.241 | 1.354.569 | +4,1% | — | — |
| idx_blks_read | 97.627 | 90.725 a 101.581 | 72.110 | -26,1% | — | — |
| heap_blks_read | 1.229.438 | 1.143.939 a 1.281.750 | 1.308.537 | +6,4% | — | — |

- **Contadores**: despejos probação 1.007.712 / evidência 278.037 / condenadas 98.079; limpos 1.302.616, sujos 81.212 (descartáveis 3.475, protegidas 77.737); escritas do bgwriter por predição 108.730 (por `usage_count=0`: 0); vítimas que sujaram de novo 2.123; idade média na probação 2.620 alocações.
- **Logs**: 5.708 `ERROR`, todos de serialização; 0 `FATAL`, `PANIC` ou `TRAP`.
- **Decisão: Descartado na triagem**: escritas de backend +300,1% (limite +125%; por transação +241%). Sem rodadas extras.
- **Observado**: acerto, leituras por transação e escritas totais por transação ficaram dentro das metas; as escritas síncronas não caíram em relação ao `EXP-05`. 96% dos despejos sujos foram de páginas protegidas; o limpador quase não deixou sujas descartáveis.
- **Vazão e p95 não são confiáveis nesta rodada**: vazão +17,7%, acima de toda a referência e parecida com a das primeiras rodadas de bateria que ficaram de fora dela (12.949 e 13.324). A triagem é sempre a primeira rodada; causa não verificada. Daqui em diante, vazão e p95 da primeira rodada servem só para descartar, nunca para aprovar.
- **Não verificado**: causa das escritas síncronas; término dos checkpoints; custo de CPU; controle `ebrespw0`; TPC-C e TPC-H.
