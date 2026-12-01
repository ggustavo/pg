# Pesquisa de gerenciamento de buffer no PostgreSQL 19: resumo único

Atualizado em 01/12 (EXP-07). Leia este arquivo primeiro. Rodadas, tabelas e validações completas estão em [docs/HISTORICO_EXPERIMENTOS.md](docs/HISTORICO_EXPERIMENTOS.md), a ser consultado só quando necessário.

## Objetivo e regras de comparação
- Criar uma nova política de gerenciamento de buffer (linha CLOCK / EBRES / PBM) para artigo. O PostgreSQL é só o motor de validação.
- Cada experimento parte da base limpa `f8d8ce3e23`, compara com parâmetros idênticos e só acrescenta GUCs (parâmetros) da própria abordagem.
- Cargas (pedido do usuário em 01/12): `ycsb` (B) decide; `tpcc` e `tpch` só para candidato promissor.

## Estado atual
| Item | Situação |
|---|---|
| Campeão da linhagem do artigo | `EXP-00-AA` (base `f8d8ce3e23`) |
| Último experimento | `EXP-07-EBRES-PREDWRITEBACK`, descartado na triagem |
| Versões compiladas | `versions/<nome>_AAAA_MM_DD_HH_MM/` (porta `5433`); `PG19_NEW` é só a oficina de código |
| Branch `PG19_NEW` no GitHub | contém o `EXP-03` (fora da linhagem); não juntar nada nela sem perguntar |
| Dados carregados nas duas portas | TPC-H SF=1; YCSB 1154 MB e TPC-C 1040 MB, com `<workload>_clean` |
| Próximo passo | Refazer referência e experimentos com 4 vCPUs, quando o usuário pedir |

## Versões nomeadas (desde 01/12)
- Compilar: `./2_compile.sh <nome>` gera `<nome>_AAAA_MM_DD_HH_MM` (hora UTC da compilação) do código que estiver em `PG19_NEW`, com build limpo.
- Cada versão congela binários, commit e parâmetros (`benchmark_pg_new.conf`). Parâmetro diferente = nova versão.
- Ligar e testar: `./start.sh <versao>`, `./4_benchbase_test.sh <carga> <base|versao> [--smoke]`. Não é preciso trocar de branch.
- Um banco só para a `5433` (`data_new/`): abordagens não podem mudar o formato dos dados em disco.
- Os resultados brutos dos ciclos #1 a #4 foram apagados em 01/12 a pedido do usuário; para eles os números abaixo são o registro que restou.

## Protocolo de medição
- Comum às duas portas (`benchmark_pg.conf`): `shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`; `io_method=worker`.
- Divisão de CPU (VPS com 4 vCPUs desde 01/12): PostgreSQL nos cores 0 e 1; BenchBase nos cores 2 e 3, junto com os agentes. Os scripts aplicam com `taskset` (`lib_targets.sh`) e cada rodada grava `cpu_affinity.txt`.
- Sempre uma instância por vez, sob a trava `/tmp/pg_benchbase_openbot.lock`; a partir do `EXP-07`, comparação com a referência fixa abaixo, com triagem de 1 rodada.
- Cargas de escrita: restaurar `<workload>_clean` com `STRATEGY FILE_COPY` antes de cada rodada.
- YCSB-B: `scalefactor=1000`, Zipf 0,99, pesos `95,0,0,5,0,0`, 4 terminais, aquecimento 60 s, medição 300 s. TPC-C: 10 armazéns. Os XML ficam em `benchbase-postgres/config/postgres/`, fora do Git.
- Até o `EXP-06`: DiD (diferença na `5433` contra a `5432`, descontada a A/A). Desde o `EXP-07`: diferença da versão contra a média da referência fixa. Em teste de duração fixa, olhar também leituras por transação.

## Referência fixa YCSB-B (desde `EXP-07`)
- **Invalidada em 01/12 pela mudança de máquina e de divisão de CPU.** A tabela abaixo é só registro (2 vCPUs compartilhados). O usuário decidiu refazer todos os experimentos; não iniciar sem pedido dele.
- Base e A/A não rodam mais (pedido do usuário). Referência: 10 rodadas do mesmo código `f8d8ce3e23`, carga, duração (300 s) e parâmetros registrados idênticos, feitas em 01/12 nos ciclos `EXP-05` e `EXP-06`: 6 de `aa_calib_2026_12_01_04_54` e 4 de `base`, em `benchbase-postgres/results/ycsb/`. Ficou de fora a primeira rodada de cada bateria (`base/2026-12-01_05-59-09` e `base/2026-12-01_08-59-58`), bem mais rápida que as demais. Não apagar.
- Refazer só com autorização do usuário, se mudar configuração, templates, XML, BenchBase ou máquina. Variação entre dias não medida; sem rodada de controle, uma mudança da máquina pode passar despercebida.

| Métrica | Média | Variação entre rodadas | Descarte imediato na triagem (1 rodada) |
|---|---|---|---|
| Acerto no cache | 92,655% | 0,02% | < +0,35 pp |
| Leituras `normal` por transação | 0,3803 | 2,4% | > +2% |
| p95 (ms) | 1,189 | 1,8% | > +9% |
| Vazão (req/s) | 11.382 | 2,9% | < −12% |
| Escritas de backend `normal` | 19.898 | 14,8% | > +125% |
| Escritas de relação por transação | 0,0481 | 2,5% | > +24% |

- Só vale rodada com os mesmos parâmetros e tempo: 60 s de aquecimento + 300 s; XML da carga com assinatura `f38f4063` (MD5, 8 primeiros caracteres, sem comentários, sem espaços e com `localhost:PORT`); `shared_buffers=128MB`, `work_mem=4MB`, `debug_io_direct=data`, `io_method=worker`, `effective_io_concurrency=16`, `io_combine_limit=16`, `track_io_timing` e `track_wal_io_timing` ligados. Só mudam os parâmetros da própria abordagem.
- Triagem: 1 rodada da versão nova. Se nenhum limite acima estourar, mais 2 rodadas e decisão pela média das 3 com os critérios do plano. Vazão e p95 dessa primeira rodada servem só para descartar; para aprovar, valem as rodadas 2 e 3.

## Experimentos
| Código | Ideia | Carga | Resultado principal | Decisão |
|---|---|---|---|---|
| `EXP-00-AA` | Calibração, binários equivalentes | TPC-H | Ruído A/A: vazão −3,21%, leituras −0,17%, acerto −0,20 pp | Base |
| `EXP-00-AA` (YCSB) | A/A com `clock` (Ciclo #4) | YCSB-B | Base 11.306 req/s, acerto 92,65%, leituras `normal` 1.325.708; `5433` 11.508 / 92,66% / 1.276.510 | Base |
| `EXP-01-OPT1A` | Lista de páginas expulsas com bônus de uso (`ff4ef465a6`) | TPC-H | Leituras `normal` −0,48% e acerto +0,12 pp (DiD) | Descartado |
| `EXP-02-PROB-CLOCK` | Admissão probatória, prioridade a índices, contador de uso maior (`1c396008c9`) | TPC-H | Leituras −0,36% / +0,24% (DiD, duas configurações) | Descartado |
| `EXP-03-INDEX-AIO-PREFETCH` | Pré-leitura assíncrona em varredura de índice (`29253e7750`) | TPC-H | Vazão +69,33%, tempo de leitura −54,14%, acerto −2,44 pp | Venceu como engenharia; **fora do artigo** |
| `EXP-04-EBRES-SWEEP` | Escolha em janela do CLOCK com previsão de reuso (`412db4cb98`) | YCSB-B | Leituras `normal` +13,25, acerto −0,96 pp, vazão −6,12, p95 +10,09 (DiD); escritas de backend 6,5× | Descartado |
| `EXP-00-AA` (YCSB, 01/12) | A/A com versões nomeadas (`aa_calib`) | YCSB-B | Base 11.800 req/s, acerto 92,63%, leituras `normal` 1.349.322; A/A 11.623 / 92,65% / 1.321.440 | Base |
| `EXP-05-EBRES-HORIZON` | Expulsa primeiro páginas sem evidência de reuso (`a52b64bf03`) | YCSB-B | Acerto +0,82 pp, leituras `normal` por transação −12,4%, p95 +8,7%, vazão −6,1% (no ruído), escritas de backend +262% (DiD) | Descartado |
| `EXP-05` ablação A1 | `ebres_sweep` do `EXP-04` com `dirty_penalty=1` (`412db4cb98`) | YCSB-B | Acerto −0,72 pp, leituras por transação +6,9%, p95 +4,8%, escritas de backend +185% (DiD) | Ablação |
| `EXP-06-EBRES-CLEANFIRST` | `EXP-05` mais preferência por página limpa, adiamento até 4 (`4f2e83a6b0`) | YCSB-B | Acerto +0,83 pp, leituras por transação −16,29%, p95 +5,43%, vazão +0,55%, escritas de backend +147,63% (DiD) | Descartado |
| `EXP-07-EBRES-PREDWRITEBACK` | Limpador em segundo plano guiado pela predição de vítima (`3b6f11396f`) | YCSB-B, triagem 1 rodada | Contra a referência fixa: acerto +0,70 pp, leituras por transação -11,4%, escritas de backend +300,1%, escritas totais por transação -1,5% | Descartado |

## O que aprendemos
- TPC-H serial em 128 MB quase não distingue políticas de substituição (efeito abaixo de 0,5% em dois experimentos).
- YCSB-B discrimina: a taxa de acerto é a métrica mais estável. Ruído A/A variou entre ciclos (leituras totais σ 2,28% no #4 e 5,5% no #5; vazão σ 6,6% no #5).
- `EXP-04`, por leitura de código: `score *= ebres_dirty_penalty` com maior `score` despejado faz páginas sujas saírem **primeiro**, o oposto do custo assimétrico do EBRES. Efeito não isolado.
- `EXP-04`: leituras de índice +61%; teste só de leitura do PG-Dev também piorou (+8,4%), logo há outra causa.
- `EXP-04` e `EXP-05`: com `ebres_sample_size=1` o bgwriter quase para (a correção proposta no `EXP-05` não teve efeito); essa ablação segue confundida.
- `EXP-05`: primeiro ganho de acerto e de leituras da linhagem, mas com p95 maior e escritas síncronas de backend 4× a A/A. Despejos: cerca de 73% em probação, 20% com evidência, 7% condenados.
- A1: com a penalidade neutra, o `ebres_sweep` ainda perde do CLOCK; pelo critério do plano, a ordem entre páginas com e sem evidência (D2) era um problema.
- Não rodados no `EXP-04`: YCSB-A, TPC-C, TPC-H de controle, custo de CPU (`pgbench`) e ablações.
- `EXP-06`: a preferência por limpa reduziu as escritas de backend em 27,69% contra o mesmo código com ela desligada, sem mudar as leituras; ainda longe da base. O controle repetiu o ganho de acerto e a piora de p95 do `EXP-05`.
- `EXP-07`: 96% dos despejos sujos foram de páginas protegidas; as escritas síncronas ficaram no nível do `EXP-05`.

## Ideias em aberto
1. Reduzir as escritas síncronas de backend mantendo o ganho de acerto (`EXP-05` a `EXP-07`).
2. Ablações do `EXP-05` não rodadas: histórico (`ebres_history_factor=0`), horizonte (0,5 / 2,0), janela (2, 4, 16), `dirty_penalty=2` em escrita.
3. Medir o limite superior com o ótimo de Belady (MIN) sobre um registro de acessos; exige instrumentação.
4. Penalizar na expulsão o custo de gravar o WAL (registro de transações), só se a penalidade de escrita der efeito.
5. Previsão por grupos de blocos para várias consultas analíticas simultâneas (prioridade baixa em 2 vCPUs).
6. Backlog: contenção em acertos de leitura; S3-FIFO, CLOCK-Pro e expulsão que prefere páginas limpas.
7. Fora do artigo (engenharia, `EXP-03`): regressões em Q9, Q5, Q12, Q4 e `io_method=io_uring`.

## Armadilhas operacionais
- Em `PG19_BASE` (dados dentro de `tmp_install`), nunca usar `2_compile.sh ... --clean`, `make clean/distclean` na raiz nem `make check`: apagam `tmp_install`, inclusive os dados.
- Versões são sempre build limpo. `make check` e builds manuais em `PG19_NEW` não afetam versões já compiladas.
- `benchmark_pg_new.conf` só pode conter GUCs existentes no código que será compilado.
- Processos permanentes (painel) iniciam fora da trava, para não herdá-la.

## Pendências
- CPU dos agentes: limitação aos cores 2 e 3 aplicada só nos processos em execução; se perde ao reiniciar o OpenBot ou a máquina. Falta `CPUAffinity=2 3` no serviço (senha de administrador recusada). Antes de medir, conferir `nproc` = 2 num shell de agente.
- Refazer a referência e todos os experimentos na nova divisão de CPU (4 vCPUs), quando o usuário pedir. Manter os resultados antigos.
- Painel (`visualization/server.py`): aceita qualquer endereço, roda em modo de depuração e tem senha padrão no código.
- Citações clássicas do plano `EXP-04` foram feitas de memória; conferir antes do artigo.
- `EXP-08-PBM-PORT` (linha de base PBM, fora da linhagem): plano pronto em `Shared/research/plans/EXP-08-PBM-PORT.md`, aguardando o Orquestrador abrir o ciclo. Pesquisa de base em `Shared/research/pbm/REPORT.md`.

## Onde está cada coisa
| Conteúdo | Local |
|---|---|
| Planos de cada experimento | `Shared/research/plans/` |
| Resumos de artigos | `Shared/research/summaries/` |
| PDFs | `biblioteca/artigos/` do Pesquisador ou `Shared/research/papers/` |
| Resultados brutos | `benchbase-postgres/results/<carga>/<base ou versao>/` |
| Código | `ggustavo/postgres`, branches `exp/*` |
