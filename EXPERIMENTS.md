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
| Resultados válidos | só a referência da base (15 rodadas, 01/12), em "Referência da base" |
| Versões compiladas | nenhuma; compilar de novo a partir das branches `exp/*` |
| Branch `PG19_NEW` no GitHub | contém o `EXP-03` (fora da linhagem); não juntar nada nela sem perguntar |
| Dados de teste | 3 pacotes congelados em `snapshots/`, gerados em 01/12 (não recriar sem pedido do usuário) |
| Próximo passo | Proposta nova do Pesquisador; depois, versão nova contra a referência da base |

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
- YCSB-B: `scalefactor=1000`, Zipf 0,99, pesos `95,0,0,5,0,0`, 4 terminais, aquecimento 60 s, medição 300 s. TPC-C: 10 armazéns, 4 terminais, 60 s + 300 s. TPC-H: SF 1, 22 consultas em série. XML em `benchbase-postgres/config/postgres/sample_*`, fora do Git.
- Comparabilidade: o `summary.md` da bateria confere commit, pacote, assinatura do XML, CPUs e parâmetros. Só mudam os parâmetros da própria abordagem.

## Referência da base
- Bateria de 01/12 (`./5_battery.sh base`): commit `f8d8ce3e23`, 5 rodadas por carga, sem rodada de aquecimento, 176 min, sem `PANIC`/`TRAP`, rodadas comparáveis. Resumo e dados por rodada: `benchbase-postgres/results_batteries/2026-12-01_18-50-24_base/` (`summary.md`, `rounds_metrics.csv`). Base não roda de novo sem autorização do usuário.
- Pacotes: `data_ycsb_scale_factor_1000` (534,8 MB), `data_tpcc_scale_factor_10` (900,2 MB), `data_tpch_scale_factor_1` (1096,7 MB); SHA-256 e linhas por tabela em `snapshots/*.json`.

| Carga | Vazão média ± desvio (CV) | p95 | Acerto no cache | Leituras de relação (total) | Escritas de relação (total) |
|---|---|---|---|---|---|
| YCSB-B | 12890 ± 193 req/s (1,49%) | 1,140 ms | 92,51% | 1525256 | 189805 |
| TPC-C (rodadas 1, 2, 4, 5, 6) | 959,2 ± 66 req/s (6,93%) | 8,44 ms | 99,01% | 697527 | 481111 |
| TPC-H | 0,172 ± 0,003 consultas/s (1,49%) | 11,2 s | 60,67% | 4143873 | 101 |

- Ruído medido: YCSB-B e TPC-H com CV de cerca de 1,5%. TPC-C com CV de 6,9%, o mais ruidoso.
- TPC-C, rodada 3 excluída a pedido do usuário (680 req/s, cerca de 25% abaixo das outras; causa não investigada, CPU não saturou). Dados em `benchbase-postgres/results_excluded/tpcc_base_2026-12-01_19-37-35/`; motivo em `EXCLUDED.md` na pasta da bateria. Substituída uma única vez pela rodada 6 (1057 req/s, a maior de todas, bateria `results_batteries/2026-12-01_20-42-16_base/`). A troca elevou a média de 884 para 959 req/s (+8,6%). Com as 6 rodadas, a média seria cerca de 913 req/s e o CV cerca de 14% (conta do Orquestrador): a variação real do TPC-C é grande; ao comparar versões, usar o desvio como margem.
- Leituras de relação (total) são as estáveis. As "leituras normal (client backend)" variam entre rodadas no TPC-H (CV 17,7%); causa não verificada (possivelmente leituras divididas entre processos de I/O com `io_method=worker`). Contadores incluem os 60 s de aquecimento interno do YCSB e do TPC-C.
- YCSB e TPC-C usam `TRANSACTION_SERIALIZABLE`: o TPC-C tem centenas de milhares de erros de serialização por rodada (informado pelo Bench-Ops, não conferido por mim). Vale a mesma configuração para base e versões; decisão sobre mantê-la fica com o usuário.
- A geração do pacote do TPC-H levou 91 min (carga lenta, causa não verificada); o usuário decidiu não corrigir, pois o pacote é gerado uma única vez.
- Triagem de versões: 1 rodada; descarte imediato se estourar um limite com folga (limites a definir pela variação da referência); senão, mais 2 rodadas e decisão pela média das 3.

## Experimentos anteriores (não refazer)
O usuário abandonou esta lista em 01/12; o Pesquisador trará uma proposta nova. As branches ficam só como registro.

| Código | Ideia | Carga | Branch | Commit |
|---|---|---|---|---|
| `EXP-01-OPT1A` | Lista de páginas expulsas com bônus de uso | TPC-H | `exp/opt1a-ghost-list` | `ff4ef465a6` |
| `EXP-02-PROB-CLOCK` | Admissão probatória, prioridade a índices, contador de uso maior | TPC-H | `exp/prob-clock-admission` | `1c396008c9` |
| `EXP-03-INDEX-AIO-PREFETCH` | Pré-leitura assíncrona em varredura de índice (engenharia, fora do artigo) | TPC-H | `exp/index-aio-prefetch` | `29253e7750` |
| `EXP-04-EBRES-SWEEP` | Escolha em janela do CLOCK com previsão de reuso | YCSB-B | `exp/ebres-sweep` | `412db4cb98` |
| `EXP-05-EBRES-HORIZON` | Expulsa primeiro páginas sem evidência de reuso | YCSB-B | `exp/ebres-horizon` | `a52b64bf03` |
| `EXP-06-EBRES-CLEANFIRST` | `EXP-05` mais preferência por página limpa | YCSB-B | `exp/ebres-cleanfirst` | `4f2e83a6b0` |
| `EXP-07-EBRES-PREDWRITEBACK` | Limpador em segundo plano guiado pela predição de vítima | YCSB-B | `exp/ebres-predwb` | `3b6f11396f` |

Planos e ideias antigos (incluindo o `EXP-08-PBM-PORT`) estão suspensos.

## Armadilhas operacionais
- Em `PG19_BASE`, não usar `make clean/distclean` nem `make check` na raiz: apagam os binários de referência (`tmp_install`).
- Versões são sempre build limpo. `make check` e builds manuais em `PG19_NEW` não afetam versões já compiladas.
- `benchmark_pg_new.conf` só pode conter GUCs existentes no código que será compilado.
- Processos permanentes (painel) iniciam fora da trava, para não herdá-la.
- `data/` é descartável: qualquer alteração manual some na próxima rodada.

## Pendências
- Conferir se o ruído do TPC-C (rodada 3) se repete quando houver uma versão nova; não investigar antes.
- Painel (`visualization/server.py`): aceita qualquer endereço, roda em modo de depuração e tem senha padrão no código.

## Onde está cada coisa
| Conteúdo | Local |
|---|---|
| Planos de cada experimento | `Shared/research/plans/` |
| Resumos de artigos | `Shared/research/summaries/` |
| PDFs | `biblioteca/artigos/` do Pesquisador ou `Shared/research/papers/` |
| Resultados brutos | `benchbase-postgres/results/<carga>/<base ou versao>/` |
| Resumo de cada bateria | `benchbase-postgres/results_batteries/<data>_<alvo>/summary.md` |
| Pacotes de dados | `snapshots/` |
| Código | `ggustavo/postgres`, branches `exp/*` |
