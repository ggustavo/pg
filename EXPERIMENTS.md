# Diário e Protocolo de Pesquisa — Otimização de Memória PostgreSQL 19

## Objetivo
Otimizar o gerenciamento de memória e buffer manager do **PostgreSQL 19** (`PG19_NEW`, porta `5433`) em comparação com a baseline intocável (`PG19_BASE`, porta `5432`), reduzindo I/O físico e melhorando throughput e latência em cargas OLAP/OLTP.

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
1. **`EXP-00-AA`** *(concluído)*: Calibração do ambiente na Etapa 1 — ativação de estatísticas de I/O (`pg_stat_io`, `pg_stat_checkpointer`, `pg_stat_wal`, `track_io_timing`, `track_wal_io_timing`), validação de `debug_io_direct=data`, suporte a backup/restore via template limpo para workloads de escrita (`tpcc`, `ycsb`), trava anti-concorrência (`flock`), calibração de `tpch` (SF=1) e teste A/A sequencial (`5432` vs `5433`).
2. **`OPT_1a` — Ghost List (`CXBGhostArray`)** *(concluído — descartado)*: Cache de metadados lock-free / 2-way set-associative com boost de `usage_count` em re-acessos recentes no `PG19_NEW`.
3. **`OPT_1b` — Ring Buffer (`BAS_BULKREAD`)** *(próximo candidato)*: Ampliação e ajuste adaptativo do ring buffer de scans respeitando AIO e `uint64 buf_state` do PG 19.
4. **`OPT_1c` — Prefix Caching**: Bypass do ring buffer nos blocos iniciais de *sequential scans* para preservar cabeçalhos e páginas iniciais quentes.
5. **`OPT_1d` — Otimização de CPU + Combinação**: Redução de contenção/overhead de estatísticas e CAS em read hits + combinação dos componentes vencedores e ajuste fino de parâmetros.
6. **Onda 2 (se houver margem)**: S3-FIFO, CAR / CLOCK-Pro, Clean-First Eviction.

---

## Registro de Experimentos

| Código | Fase | Workload | Hipótese / Alteração | GUC Config | Base (req/s) | New (req/s) | Delta % | Hit Ratio (Base / New) | I/O Reads (Base / New) | Read Time ms (Base / New) | Status | Decisão | Observações |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `EXP-00-AA` | `stage_1_calibration` | `tpch` | Teste A/A (`PG19_BASE` vs `PG19_NEW` idênticos) com métricas completas de I/O e `debug_io_direct=data` | `benchmark_pg.conf` (`shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`, `log_checkpoints=on`) | 0.16736 | 0.16199 | -3.21% | 60.79% / 60.59% | 4.155.232 / 4.148.175 (-0.17%) | 308.343 / 318.804 (+3.39%) | Concluído | Calibrado | 5 rodadas limpas SF=1 (2×5432, 3×5433); trava `flock` adicionada |
| `EXP-01-OPT1A` | `opt_1a_completed` | `tpch` | Ghost List 2-way lock-free em shmem (`CXBGhostArray`, `256 KiB`) com boost `usage_count=3` em misses `context=normal` (`strategy==NULL`) | `buffer_ghost_list_size_factor=2`, `buffer_ghost_list_boost=3` (`exp/opt1a-ghost-list`, `ff4ef465a6`) | 0.17530 | 0.17279 | -1.43% | 60.79% / 60.71% | 4.145.769 / 4.129.702 (-0.39%) | 293.032 / 296.708 (+1.25%) | Concluído | Descartado | 5 rodadas intercaladas (3×5433, 2×5432); sinal real vs A/A de 5433 (`-0.48%` reads normais, `+0.12 pp` hit ratio) abaixo do limiar de aceite (`>=1.5%` / `+0.50 pp`) e de ajuste fino (`>=0.5%` / `+0.25 pp`) |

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
- *Nota de auditoria*: 4 diretórios intermediários sobrepostos durante a transição (`19-40-58`, `19-41-08` em `5433`; `19-43-36`, `19-43-45` em `5432`) foram isolados em `benchbase-postgres/results_contaminated/`.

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
