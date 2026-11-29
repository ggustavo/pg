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
2. **`OPT_1a` — Ghost List (`CXBGhostArray`)** *(próximo)*: Cache de metadados lock-free / direct-mapped com boost de `usage_count` em re-acessos recentes no `PG19_NEW`.
3. **`OPT_1b` — Ring Buffer (`BAS_BULKREAD`)**: Ampliação e ajuste adaptativo do ring buffer de scans respeitando AIO e `uint64 buf_state` do PG 19.
4. **`OPT_1c` — Prefix Caching**: Bypass do ring buffer nos blocos iniciais de *sequential scans* para preservar cabeçalhos e páginas iniciais quentes.
5. **`OPT_1d` — Otimização de CPU + Combinação**: Redução de contenção/overhead de estatísticas e CAS em read hits + combinação dos componentes vencedores e ajuste fino de parâmetros.
6. **Onda 2 (se houver margem)**: S3-FIFO, CAR / CLOCK-Pro, Clean-First Eviction.

---

## Registro de Experimentos

| Código | Fase | Workload | Hipótese / Alteração | GUC Config | Base (req/s) | New (req/s) | Delta % | Hit Ratio (Base / New) | I/O Reads (Base / New) | Read Time ms (Base / New) | Status | Decisão | Observações |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `EXP-00-AA` | `stage_1_calibration` | `tpch` | Teste A/A (`PG19_BASE` vs `PG19_NEW` idênticos) com métricas completas de I/O e `debug_io_direct=data` | `benchmark_pg.conf` (`shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`, `log_checkpoints=on`) | 0.16736 | 0.16199 | -3.21% | 60.79% / 60.59% | 4.155.232 / 4.148.175 (-0.17%) | 308.343 / 318.804 (+3.39%) | Concluído | Calibrado | 5 rodadas limpas SF=1 (2×5432, 3×5433); trava `flock` adicionada |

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
