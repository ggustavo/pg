# Pesquisa de gerenciamento de buffer no PostgreSQL 19: resumo único

Atualizado em 01/12. Leia este arquivo primeiro. Os resultados anteriores (máquina de 2 vCPUs) foram excluídos a pedido do usuário; nenhum número antigo vale como referência.

## Objetivo e regras de comparação
- Criar uma nova política de gerenciamento de buffer (linha CLOCK / EBRES / PBM) para artigo. O PostgreSQL é só o motor de validação.
- Cada experimento parte da base limpa `f8d8ce3e23`, compara com parâmetros idênticos e só acrescenta GUCs (parâmetros) da própria abordagem.
- Cargas (pedido do usuário em 01/12): `ycsb` (B) decide; `tpcc` e `tpch` só para candidato promissor.

## Estado atual
| Item | Situação |
|---|---|
| Base de comparação | `PG19_BASE`, commit `f8d8ce3e23` |
| Resultados válidos | nenhum ainda |
| Versões compiladas | nenhuma; compilar de novo a partir das branches `exp/*` |
| Branch `PG19_NEW` no GitHub | contém o `EXP-03` (fora da linhagem); não juntar nada nela sem perguntar |
| Dados carregados nas duas portas | TPC-H SF=1; YCSB e TPC-C, com `<workload>_clean` |
| Próximo passo | Criar a referência e refazer os experimentos, só quando o usuário pedir |

## Versões nomeadas
- Compilar: `./2_compile.sh <nome>` gera `<nome>_AAAA_MM_DD_HH_MM` (hora UTC da compilação) do código que estiver em `PG19_NEW`, com build limpo.
- Cada versão congela binários, commit e parâmetros (`benchmark_pg_new.conf`). Parâmetro diferente = nova versão.
- Ligar e testar: `./start.sh <versao>`, `./4_benchbase_test.sh <carga> <base|versao> [--smoke]`. Não é preciso trocar de branch.
- Um banco só para a `5433` (`data_new/`): abordagens não podem mudar o formato dos dados em disco.

## Protocolo de medição
- Comum às duas portas (`benchmark_pg.conf`): `shared_buffers=128MB`, `debug_io_direct=data`, `track_io_timing=on`, `track_wal_io_timing=on`; `io_method=worker`.
- Divisão de CPU (VPS com 4 vCPUs desde 01/12): PostgreSQL nos cores 0 e 1; BenchBase nos cores 2 e 3, junto com os agentes. Os scripts aplicam com `taskset` (`lib_targets.sh`) e cada rodada grava `cpu_affinity.txt`. Agentes ficam nos cores 2 e 3 por `/etc/systemd/system/openbot.service.d/cpu-affinity.conf`.
- Sempre uma instância por vez, sob a trava `/tmp/pg_benchbase_openbot.lock`.
- Cargas de escrita: restaurar `<workload>_clean` com `STRATEGY FILE_COPY` antes de cada rodada.
- YCSB-B: `scalefactor=1000`, Zipf 0,99, pesos `95,0,0,5,0,0`, 4 terminais, aquecimento 60 s, medição 300 s. TPC-C: 10 armazéns. Os XML ficam em `benchbase-postgres/config/postgres/`, fora do Git.
- YCSB-B de comparação: XML com assinatura `f38f4063` (MD5, 8 primeiros caracteres, sem comentários, sem espaços e com `localhost:PORT`); `work_mem=4MB`, `effective_io_concurrency=16`, `io_combine_limit=16`. Só mudam os parâmetros da própria abordagem.

## Referência YCSB-B
- **Ainda não existe.** Será criada com a base `f8d8ce3e23` na divisão de CPU atual. Depois de criada, base e A/A não rodam de novo sem autorização do usuário.
- Triagem: 1 rodada da versão nova; descarte imediato se estourar um limite com folga (limites a definir pela variação da nova referência); senão, mais 2 rodadas e decisão pela média das 3. Vazão e p95 da primeira rodada servem só para descartar.

## Experimentos a refazer
| Código | Ideia | Carga | Branch | Commit |
|---|---|---|---|---|
| `EXP-01-OPT1A` | Lista de páginas expulsas com bônus de uso | TPC-H | `exp/opt1a-ghost-list` | `ff4ef465a6` |
| `EXP-02-PROB-CLOCK` | Admissão probatória, prioridade a índices, contador de uso maior | TPC-H | `exp/prob-clock-admission` | `1c396008c9` |
| `EXP-03-INDEX-AIO-PREFETCH` | Pré-leitura assíncrona em varredura de índice (engenharia, fora do artigo) | TPC-H | `exp/index-aio-prefetch` | `29253e7750` |
| `EXP-04-EBRES-SWEEP` | Escolha em janela do CLOCK com previsão de reuso | YCSB-B | `exp/ebres-sweep` | `412db4cb98` |
| `EXP-05-EBRES-HORIZON` | Expulsa primeiro páginas sem evidência de reuso | YCSB-B | `exp/ebres-horizon` | `a52b64bf03` |
| `EXP-06-EBRES-CLEANFIRST` | `EXP-05` mais preferência por página limpa | YCSB-B | `exp/ebres-cleanfirst` | `4f2e83a6b0` |
| `EXP-07-EBRES-PREDWRITEBACK` | Limpador em segundo plano guiado pela predição de vítima | YCSB-B | `exp/ebres-predwb` | `3b6f11396f` |

Os parâmetros de cada abordagem estão nos planos. `EXP-08-PBM-PORT` (linha de base PBM, fora da linhagem) ainda não foi executado.

## Armadilhas operacionais
- Em `PG19_BASE` (dados dentro de `tmp_install`), nunca usar `2_compile.sh ... --clean`, `make clean/distclean` na raiz nem `make check`: apagam `tmp_install`, inclusive os dados.
- Versões são sempre build limpo. `make check` e builds manuais em `PG19_NEW` não afetam versões já compiladas.
- `benchmark_pg_new.conf` só pode conter GUCs existentes no código que será compilado.
- Processos permanentes (painel) iniciam fora da trava, para não herdá-la.

## Pendências
- Criar a referência e refazer os experimentos (4 vCPUs), quando o usuário pedir.
- Painel (`visualization/server.py`): aceita qualquer endereço, roda em modo de depuração e tem senha padrão no código.
- Citações clássicas do plano `EXP-04` foram feitas de memória; conferir antes do artigo.
- `EXP-08-PBM-PORT`: plano em `Shared/research/plans/EXP-08-PBM-PORT.md`; pesquisa de base em `Shared/research/pbm/REPORT.md`.

## Onde está cada coisa
| Conteúdo | Local |
|---|---|
| Planos de cada experimento | `Shared/research/plans/` |
| Resumos de artigos | `Shared/research/summaries/` |
| PDFs | `biblioteca/artigos/` do Pesquisador ou `Shared/research/papers/` |
| Resultados brutos | `benchbase-postgres/results/<carga>/<base ou versao>/` |
| Código | `ggustavo/postgres`, branches `exp/*` |
