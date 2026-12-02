# Pesquisa de gerenciamento de buffer no PostgreSQL 19: resumo único

Atualizado em 01/12. Leia este arquivo primeiro; índice dos experimentos e baterias: `Shared/experiments/index.md`. Os resultados anteriores (máquina de 2 vCPUs) foram excluídos a pedido do usuário; nenhum número antigo vale como referência.

## Objetivo e regras de comparação
- Criar uma nova política de gerenciamento de buffer (linha CLOCK / EBRES / PBM) para artigo. O PostgreSQL é só o motor de validação.
- Cada experimento parte da base limpa `f8d8ce3e23`, compara com parâmetros idênticos e só acrescenta GUCs (parâmetros) da própria abordagem.
- Cargas (pedido do usuário em 01/12): `ycsb` (B) decide; `tpcc` e `tpch` só para candidato promissor.

## Estado atual
| Item | Situação |
|---|---|
| Base de comparação | `PG19_BASE`, commit `f8d8ce3e23` |
| Resultados válidos | **PBM (02/12, sem aquecimento, HEAD `b50557480e`)**: 4 baterias ABBAAB em `Shared/experiments/` (`ycsb_b/scale_factor_1000/ex_2026-12-02_1532_EXP08_off-vs-all`, `tpch/scale_factor_1/ex_2026-12-02_1641_EXP08_off-vs-all`, `ycsb_b/scale_factor_1000/ex_2026-12-02_1655_EXP08_nostack-vs-all`, `tpch/scale_factor_1/ex_2026-12-02_1730_EXP08_nostack-vs-all`; `summary.md` e `summary_antigo_make5.md` em cada uma; lista em `Shared/experiments/index.md`). Base de 01/12: só o TPC-H (sem aquecimento). Rodadas de YCSB e TPC-C com aquecimento de 60 s foram apagadas a pedido do usuário (inclusive a base de 01/12): YCSB-B e TPC-C **sem base nova** (não liberada; fica para antes dos experimentos da nova política) |
| Versões compiladas | **Atuais (HEAD `b50557480e`, ramo `pbm-port`, sem cassert)**: `pbm_off_2026_12_02_15_06` (`pbm_enabled=off`), `pbm_all_2026_12_02_15_08` (`pbm_enabled=on` + `pbm_empty_stack=on`, baseline do artigo), `pbm_all_nostack_2026_12_02_15_10` (`pbm_enabled=on` + `pbm_empty_stack=off`). As versões antigas de 02/12 (`pbm_off_…04_41`, `pbm_all_…04_43`, `pbm_bgw_…11_35`) foram apagadas a pedido do usuário |
| Branch `PG19_NEW` no GitHub | contém o `EXP-03` (fora da linhagem); não juntar nada nela sem perguntar |
| Dados de teste | 3 pacotes congelados em `snapshots/`, gerados em 01/12 (não recriar sem pedido do usuário) |
| Próximo passo | Backlog em `Shared/research/plans/ORDEM.md`: `ORG-01` concluído (02/12); próximo **`ORG-02`** (painel: grupos, médias e incerteza), depois **`EXP-08-PBM-VALIDADE`** (ameaças à validade do porte). Política nova (ex-`EXP-09-BAC`) é só ideia, fora do backlog. `perf` (C1) não liberado pelo usuário (02/12) |

## Versões nomeadas
- Compilar: `./2_compile.sh <nome>` gera `<nome>_AAAA_MM_DD_HH_MM` (hora UTC da compilação) do código que estiver em `PG19_NEW`, com build limpo.
- Cada versão congela binários, commit e parâmetros (`benchmark_pg_new.conf`). Parâmetro diferente = nova versão.
- Medir: `./5_battery.sh <base|versao>` (bateria) ou `./4_benchbase_test.sh <carga> <base|versao> [--smoke]` (uma rodada).
- Base e versões usam os mesmos pacotes de dados: abordagens não podem mudar o formato em disco.

## Protocolo de medição
- Responsável pelos experimentos e scripts: Bench-Ops.
- Dados: um pacote por carga (`data_ycsb_scale_factor_1000`, `data_tpcc_scale_factor_10`, `data_tpch_scale_factor_1`), gerado uma única vez com a base (`./3_create_snapshot.sh all`): cluster novo, carga, `VACUUM (FREEZE, ANALYZE)`, `CHECKPOINT`, desligamento limpo, `tar`+`zstd`, SHA-256, somente leitura. Nunca apagar nem recriar sem pedido do usuário.
- Antes de cada rodada (automático): desligar, apagar `data/` inteira, conferir o SHA-256, descompactar, `sync`, ligar e zerar estatísticas. Depois: desligar e guardar o `server.log` no resultado.
- Comum a todos os alvos (`benchmark_pg.conf`): `shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`; `io_method=worker`.
- CPU (4 vCPUs): PostgreSQL nos cores 0 e 1; BenchBase nos cores 2 e 3, junto com os agentes (`lib_targets.sh` e `/etc/systemd/system/openbot.service.d/cpu-affinity.conf`). Cada rodada grava `cpu_affinity.txt`.
- Uma instância por vez, sob a trava `/tmp/pg_benchbase_openbot.lock` (a bateria segura a trava do começo ao fim).
- YCSB-B: `scalefactor=1000`, Zipf 0,99, pesos `95,0,0,5,0,0`, 4 terminais, **sem aquecimento** (`<warmup>0</warmup>`, decisão do usuário em 02/12), medição 300 s. TPC-C: 10 armazéns, 4 terminais, sem aquecimento, 300 s. TPC-H: SF 1, 22 consultas em série. XML em `benchbase-postgres/config/postgres/sample_*`, fora do Git.
- Comparabilidade: o `summary.md` da bateria confere commit, pacote, assinatura do XML, CPUs e parâmetros. Só mudam os parâmetros da própria abordagem.

## Referência da base
- Bateria de 01/12 (`./5_battery.sh base`): commit `f8d8ce3e23`, 5 rodadas por carga, sem rodada de aquecimento, 176 min, sem `PANIC`/`TRAP`, rodadas comparáveis. Resumo: `Shared/experiments/tpch/scale_factor_1/ex_2026-12-01_1957_BASE_clock/summary_antigo_make5.md` (as 3 cargas; só o TPC-H tem rodadas em disco); restos (`rounds.tsv`, `rounds_metrics.csv`, `logs/`) em `benchbase-postgres/results_batteries/2026-12-01_18-50-24_base/`. Análise: `Shared/research/analyses/BASE-analise.md`. Base não roda de novo sem autorização do usuário.
- Pacotes: `data_ycsb_scale_factor_1000` (534,8 MB), `data_tpcc_scale_factor_10` (900,2 MB), `data_tpch_scale_factor_1` (1096,7 MB); SHA-256 e linhas por tabela em `snapshots/*.json`.

| Carga | Vazão média ± desvio (CV) | p95 | Acerto no cache | Leituras de relação (total) | Escritas de relação (total) |
|---|---|---|---|---|---|
| YCSB-B | 12890 ± 193 req/s (1,49%) | 1,140 ms | 92,51% | 1525256 | 189805 |
| TPC-C (rodadas 1, 2, 4, 5, 6) | 959,2 ± 66 req/s (6,93%) | 8,44 ms | 99,01% | 697527 | 481111 |
| TPC-H | 0,172 ± 0,003 consultas/s (1,49%) | 11,2 s | 60,67% | 4143873 | 101 |

- Ruído medido: YCSB-B e TPC-H com CV de cerca de 1,5%. TPC-C com CV de 6,9%, o mais ruidoso.
- TPC-C: a rodada 3 foi trocada pela rodada 6 (a pedido do usuário; 680 req/s, 25% abaixo das outras, causa desconhecida). A troca elevou a média de 884 para 959 req/s. Com as 6 rodadas, a média seria cerca de 913 req/s e o CV cerca de 14%: ao comparar versões, usar o desvio como margem.
- Leituras de relação (total) são as estáveis. As "leituras normal (client backend)" variam entre rodadas no TPC-H (CV 17,7%); causa não verificada (possivelmente leituras divididas entre processos de I/O com `io_method=worker`). Contadores incluem os 60 s de aquecimento interno do YCSB e do TPC-C.
- YCSB e TPC-C usam `TRANSACTION_SERIALIZABLE`: o TPC-C tem centenas de milhares de erros de serialização por rodada (informado pelo Bench-Ops, não conferido por mim). Vale a mesma configuração para base e versões; decisão sobre mantê-la fica com o usuário.
- A geração do pacote do TPC-H levou 91 min (carga lenta, causa não verificada); o usuário decidiu não corrigir, pois o pacote é gerado uma única vez.
- Triagem de versões: 1 rodada; descarte imediato se estourar um limite com folga (limites a definir pela variação da referência); senão, mais 2 rodadas e decisão pela média das 3.

## Armadilhas operacionais
- Em `PG19_BASE`, não usar `make clean/distclean` nem `make check` na raiz: apagam os binários de referência (`tmp_install`).
- Versões são sempre build limpo. `make check` e builds manuais em `PG19_NEW` não afetam versões já compiladas.
- `benchmark_pg_new.conf` só pode conter GUCs existentes no código que será compilado.
- Processos permanentes (painel) iniciam fora da trava, para não herdá-la.
- `data/` é descartável: qualquer alteração manual some na próxima rodada.

## Pendências
- `EXP-08-PBM-PORT` (porte do PBM como linha de base, fora da linhagem): ramo `pbm-port`. Revisões 1 e 2 concluídas em 02/12 (planos `EXP-08-PBM-REVIEW.md` e `-2.md` em `Shared/research/plans/`; evidências em `Shared/research/reviews/`). Liberado para medir em 02/12: HEAD `8703af4834`, nenhum item B falhando (R2-F5, R2-R1/R2/R4, R2-G1); T7 216980 decisões 100% iguais; `make check` cassert 243/243. Medição: YCSB-B pareado `pbm_off`/`pbm_all` (ordem ABBAAB, sem rodar a base) e TPC-C/TPC-H só para detectar bug. **Bateria de 02/12 concluída, sem defeito do porte** (3ª revisão, `EXP-08-PBM-REVIEW-3.md`): YCSB-B pareado `pbm_all`−`pbm_off` (3 pares, IC95%): acerto +0,72 pp, leituras/req −9,3%, escritas de backend/req +194% (política herdada: o PBM devolve a vítima antes do relógio, o bgwriter fica sem trabalho, `buffers_clean`=0; original igual por leitura de código, não medido), escritas totais −28%, CPU/req e p95 não detectáveis, vazão só informativa (CV do controle 8,9%). TPC-C `pbm_all` 847 req/s (CV 17,7%), TPC-H 0,164 q/s, acerto 61,15%: só descrevem o `pbm_all` (sem par). `evictions_invalid` no TPC-H = colisão de `BufferAlloc` do PG19 + buffers nunca usados. Invariantes 0, sem estouros. A referência de 01/12 serve para checagem grossa (70% de vazão, 5 pp de acerto); a comparação fina usa o pareamento, porque a máquina variou em 02/12 (causa desconhecida).
- `EXP-08-PBM-BGW` (confirmação, não é política nova do artigo): ramo `pbm-port`, HEAD `37aba8932c`, GUC `pbm_original_bgwriter` (padrão off) = `PinBuffer`/`SyncOneBuffer` do PBM original, para medir se as escritas de backend (+194% no `pbm_all`) são política herdada. Plano `EXP-08-PBM-REVIEW-4.md`; nenhum item B aberto (R1 C: conferir no par pelo `pg_stat_io` contexto vacuum); **medido em 02/12: CONFIRMA a hipótese (política herdada)**: par YCSB-B `pbm_all_2026_12_02_04_43` (A) → `pbm_bgw_2026_12_02_11_35` (B): `buffers_clean` B=4855 (A=0), escritas de backend/req 0,03462→0,03474 (+0,35%), acerto +0,01 pp, leituras/req +2,2%, CPU/req +4,4% (acompanha a queda de vazão de 3,5%, ruído), usagecount máx 1, inv=0, vacuum sem efeito (R1 fechado no YCSB-B). Um par só, sem IC; sem pendência B/C (parecer do Pesquisador). O original no PG14 continua só por leitura de código. Summary: `benchbase-postgres/results_batteries/2026-12-02_11-44-54_PBM_BGW_par_A_B/summary.md`. Critério usado: confirma se `buffers_clean`(B) ≤ 16384 e |Δ| escritas de backend/req ≤ 20%; hipótese alternativa se `buffers_clean` > 32768 e escritas de backend ≤ 50% do A; resto ambíguo → ABBA.
- `EXP-08-PBM-REVIEW-5` (baseline PBM o mais próximo do original, decisão do usuário 02/12): ramo `pbm-port`, HEAD `b50557480e`. Com `pbm_enabled=on`: `usage_count` congelado, bgwriter do original, sem anéis (GUCs alternativas removidas); pilha de buffers vazios (`pbm_empty_stack`, padrão on, como a lista livre do original). Revisão de fidelidade (Pesquisador) sem item B aberto; `make check` cassert 243/243 (PBM off) e 242/243 com PBM on (falha esperada só do teste `stats`, 3 comparações que exigem anel); smokes YCSB/TPC-H 0 TRAP, replay 100% igual; R5b (índice, bitmap e paralelo vs original) 0 diferença bit a bit. Liberado para medir em 02/12: nova base YCSB-B sem aquecimento (5 rodadas); YCSB-B e TPC-H pareados `pbm_off`×`pbm_all` (ABBAAB, 6 rodadas); D1: `pbm_all` (pilha) × `pbm_all_nostack`. Plano `EXP-08-PBM-REVIEW-5.md`; sem aquecimento (`warmup 0`) em todas as medições.
- **EXP-08 medição do `EXP-08-PBM-REVIEW-5` (02/12, sem defeito, parecer do Pesquisador na seção "5ª revisão — medição" de `Shared/research/reviews/EXP-08-review-fidelidade.md`)**: PBM − CLOCK (`pbm_all` − `pbm_off`, 3 pares, IC95%). YCSB-B: acerto +0,77 pp, leituras/req −10,6%, escritas de backend/req +219% (política herdada), escritas totais −27,8%, CPU/p95 não detectáveis, vazão só informativa (CV do controle 7,4%). TPC-H: acerto +0,52 pp, vazão −10,7%, CPU/consulta +21%, escritas totais −20%, leituras −1% (abaixo do piso). TPC-H classificado como C: característica provável do baseline (custo de contabilidade do PBM por expulsão, ~5–9 µs, e fim dos anéis); atribuição por `perf` pendente (C1). Pilha de buffers vazios (D1): nada acima dos pisos em YCSB-B nem TPC-H (fica pela fidelidade ao original). Notas: cabeçalho "300 s" do resumo do TPC-H está errado (a rodada é uma passada de 22 consultas, ~126 s); `regression.diffs` do R1 não guardado.
- Ideia de política nova (ex-`EXP-09-BAC`), retirada do backlog pelo usuário em 02/12 (primeiro entender o PBM): `Shared/research/ideas/IDEIA-politica-BAC.md`. Não repassar.
- PostgreSQL 14 / PBM original: **adiado pelo usuário em 01/12**. Nenhuma tarefa com PG14 (builds, porta 5434, pacotes novos, `pgbench`, âncora; saíram do EXP-08). Ideia registrada em `Shared/research/ideas/09-ideia-pg14-originais-adiada.md`.
- Conferir se o ruído do TPC-C (rodada 3) se repete quando houver uma versão nova; não investigar antes.
- Painel (`visualization/server.py`): aceita qualquer endereço, roda em modo de depuração e tem senha padrão no código.

## Onde está cada coisa
| Conteúdo | Local |
|---|---|
| Índice dos experimentos (porta de entrada) | `Shared/experiments/index.md` |
| Planos de cada experimento | `Shared/research/plans/` (backlog em `ORDEM.md`) |
| Análises, revisões, ideias, texto do artigo | `Shared/research/analyses/`, `reviews/`, `ideas/`, `article/` |
| Resumos de artigos | `Shared/research/summaries/` |
| PDFs | `biblioteca/artigos/` do Pesquisador ou `Shared/research/papers/` |
| Resultados brutos | `Shared/experiments/<benchmark>/scale_factor_<x>/ex_<data>_<hora>_<ID>_<rótulo>/raw/<posição>_<braço>/` |
| Resumo de cada bateria | `summary.md` e `meta.json` na pasta da bateria em `Shared/experiments/` |
| Pacotes de dados | `snapshots/` |
| Código | `ggustavo/postgres` |
