# Pesquisa de gerenciamento de buffer no PostgreSQL 19: resumo único

Atualizado em 01/12 (versões nomeadas). Leia este arquivo primeiro. Rodadas, tabelas e validações completas estão em [docs/HISTORICO_EXPERIMENTOS.md](docs/HISTORICO_EXPERIMENTOS.md), a ser consultado só quando necessário.

## Objetivo e regras de comparação
- Criar uma nova política de gerenciamento de buffer (linha CLOCK / EBRES / PBM) para artigo. O PostgreSQL é só o motor de validação.
- Cada experimento parte da base limpa `f8d8ce3e23`, compara com parâmetros idênticos e só acrescenta GUCs (parâmetros) da própria abordagem.
- Prioridade de carga: `ycsb` > `tpcc` > `tpch` (controle).

## Estado atual
| Item | Situação |
|---|---|
| Campeão da linhagem do artigo | `EXP-00-AA` (base `f8d8ce3e23`) |
| Último experimento | `EXP-04-EBRES-SWEEP`, descartado |
| Versões compiladas | `versions/<nome>_AAAA_MM_DD_HH_MM/` (porta `5433`); `PG19_NEW` é só a oficina de código |
| Branch `PG19_NEW` no GitHub | contém o `EXP-03` (fora da linhagem); não juntar nada nela sem perguntar |
| Dados carregados nas duas portas | TPC-H SF=1; YCSB 1154 MB e TPC-C 1040 MB, com `<workload>_clean` |
| Próximo passo sugerido | Revisar a penalidade de página suja e repetir YCSB-B com `ebres_dirty_penalty=1` |

## Versões nomeadas (desde 01/12)
- Compilar: `./2_compile.sh <nome>` gera `<nome>_AAAA_MM_DD_HH_MM` (hora UTC da compilação) do código que estiver em `PG19_NEW`, com build limpo.
- Cada versão congela binários, commit e parâmetros (`benchmark_pg_new.conf`). Parâmetro diferente = nova versão.
- Ligar e testar: `./start.sh <versao>`, `./4_benchbase_test.sh <carga> <base|versao> [--smoke]`. Não é preciso trocar de branch.
- Um banco só para a `5433` (`data_new/`): abordagens não podem mudar o formato dos dados em disco.
- Os resultados brutos dos ciclos #1 a #4 foram apagados em 01/12 a pedido do usuário; os números abaixo são o registro que restou. Refazer a A/A antes da próxima comparação.

## Protocolo de medição
- Comum às duas portas (`benchmark_pg.conf`): `shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`; `io_method=worker`.
- Sempre uma instância por vez, sob a trava `/tmp/pg_benchbase_openbot.lock`; rodadas intercaladas (3× `5433`, 2× `5432`); calibração A/A (mesma política nas duas) por carga.
- Cargas de escrita: restaurar `<workload>_clean` com `STRATEGY FILE_COPY` antes de cada rodada.
- YCSB-B: `scalefactor=1000`, Zipf 0,99, pesos `95,0,0,5,0,0`, 4 terminais, aquecimento 60 s, medição 300 s. TPC-C: 10 armazéns. Os XML ficam em `benchbase-postgres/config/postgres/`, fora do Git.
- DiD: diferença na `5433` contra a `5432`, descontada a diferença da A/A. Em teste de duração fixa, olhar também leituras por transação.

## Experimentos
| Código | Ideia | Carga | Resultado principal | Decisão |
|---|---|---|---|---|
| `EXP-00-AA` | Calibração, binários equivalentes | TPC-H | Ruído A/A: vazão −3,21%, leituras −0,17%, acerto −0,20 pp | Base |
| `EXP-00-AA` (YCSB) | A/A com `clock` (Ciclo #4) | YCSB-B | Base 11.306 req/s, acerto 92,65%, leituras `normal` 1.325.708; `5433` 11.508 / 92,66% / 1.276.510 | Base |
| `EXP-01-OPT1A` | Lista de páginas expulsas com bônus de uso (`ff4ef465a6`) | TPC-H | Leituras `normal` −0,48% e acerto +0,12 pp (DiD) | Descartado |
| `EXP-02-PROB-CLOCK` | Admissão probatória, prioridade a índices, contador de uso maior (`1c396008c9`) | TPC-H | Leituras −0,36% / +0,24% (DiD, duas configurações) | Descartado |
| `EXP-03-INDEX-AIO-PREFETCH` | Pré-leitura assíncrona em varredura de índice (`29253e7750`) | TPC-H | Vazão +69,33%, tempo de leitura −54,14%, acerto −2,44 pp | Venceu como engenharia; **fora do artigo** |
| `EXP-04-EBRES-SWEEP` | Escolha em janela do CLOCK com previsão de reuso (`412db4cb98`) | YCSB-B | Leituras `normal` +13,25, acerto −0,96 pp, vazão −6,12, p95 +10,09 (DiD); escritas de backend 6,5× | Descartado |

## O que aprendemos
- TPC-H serial em 128 MB quase não distingue políticas de substituição (efeito abaixo de 0,5% em dois experimentos).
- YCSB-B discrimina: a taxa de acerto é estável (variação perto de 0,01%); leituras totais variam (σ A/A 2,28%).
- `EXP-04`, por leitura de código: `score *= ebres_dirty_penalty` com maior `score` despejado faz páginas sujas saírem **primeiro**, o oposto do custo assimétrico do EBRES. Efeito não isolado.
- `EXP-04`: leituras de índice +61%; teste só de leitura do PG-Dev também piorou (+8,4%), logo há outra causa.
- `EXP-04`: com `ebres_sample_size=1` o bgwriter quase para, o que confunde essa ablação.
- Não rodados no `EXP-04`: YCSB-A, TPC-C, TPC-H de controle, custo de CPU (`pgbench`) e ablações.

## Ideias em aberto
1. Corrigir ou inverter a penalidade de página suja; isolar com valor 1,0 (sem recompilar).
2. Investigar a alta de leituras de índice e o cenário só de leitura.
3. Ablações: histórico (`ebres_history_factor=0`), tamanho da janela (4, 16), `ebres_alpha` (0,25 / 0,75).
4. Medir o limite superior com o ótimo de Belady (MIN) sobre um registro de acessos; exige instrumentação.
5. Admissão que descarta cedo páginas cujo reuso previsto passa do horizonte do cache.
6. Penalizar na expulsão o custo de gravar o WAL (registro de transações), só se a penalidade de escrita der efeito.
7. Previsão por grupos de blocos para várias consultas analíticas simultâneas (prioridade baixa em 2 vCPUs).
8. Backlog: contenção em acertos de leitura; S3-FIFO, CLOCK-Pro e expulsão que prefere páginas limpas.
9. Fora do artigo (engenharia, `EXP-03`): regressões em Q9, Q5, Q12, Q4 e `io_method=io_uring`.

## Armadilhas operacionais
- Em `PG19_BASE` (dados dentro de `tmp_install`), nunca usar `2_compile.sh ... --clean`, `make clean/distclean` na raiz nem `make check`: apagam `tmp_install`, inclusive os dados.
- Versões são sempre build limpo. `make check` e builds manuais em `PG19_NEW` não afetam versões já compiladas.
- `benchmark_pg_new.conf` só pode conter GUCs existentes no código que será compilado.
- Processos permanentes (painel) iniciam fora da trava, para não herdá-la.

## Pendências
- Painel (`visualization/server.py`): aceita qualquer endereço, roda em modo de depuração e tem senha padrão no código.
- Citações clássicas do plano `EXP-04` foram feitas de memória; conferir antes do artigo.

## Onde está cada coisa
| Conteúdo | Local |
|---|---|
| Planos de cada experimento | `Shared/research/plans/` |
| Resumos de artigos | `Shared/research/summaries/` |
| PDFs | `biblioteca/artigos/` do Pesquisador ou `Shared/research/papers/` |
| Resultados brutos | `benchbase-postgres/results/<carga>/<base ou versao>/` |
| Código | `ggustavo/postgres`, branches `exp/*` |
