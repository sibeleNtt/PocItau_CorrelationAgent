# Consultas Datadog na investigação

Para cada janela (baseline e atual), `DatadogQueryBuilder` recebe os alvos da
investigação e constrói uma consulta OR combinada para APM. A coleta de logs
está desativada por tempo indeterminado; a chamada de busca permanece comentada
em `health_snapshot.py` e essa situação é registrada no log e no snapshot, sem
ser interpretada como ausência de erros.

As métricas usam o endpoint v2 `POST /api/v2/query/timeseries`. Todas as queries
dos alvos de uma janela são enviadas juntas; cada query recebe um nome
identificador, e a resposta é associada ao alvo/métrica pela posição da query e
`query_index`. A baseline e a janela atual são consultadas separadamente,
resultando normalmente em duas requisições HTTP de métricas por execução.

A classe `DatadogQueryBuilder` centraliza a construção das queries e mantém os
filtros por alvo. Métricas de latência usam a agregação `p95`; demais métricas
continuam usando `avg`. A métrica de latência no Datadog precisa ser do tipo
Distribution, com percentis habilitados; sem essa configuração, a consulta p95
pode não retornar dados. A resposta temporal do endpoint é resumida no snapshot
com média, mínimo, máximo e último dos pontos p95 retornados, mantendo esses
valores no objeto `metrics[...].p95`. A comparação usa a média dos pontos p95
retornados para cada janela. A regra determinística só sinaliza degradação se
esse p95 atual for pelo menos 500 ms e tiver aumentado 50% ou mais contra a
baseline. Ambas as condições são necessárias; baseline zero ou p95 indisponível
não gera comparação relativa válida.

As taxas de erro (`error_rate` e `error_ratio`) são expostas como percentuais no
objeto de saída. Para logs, a degradação exige aumento relativo de pelo menos
10% no `error_ratio` atual contra a baseline (por exemplo, de 10% para 11%).
Esse limite não significa 10 pontos percentuais; a diferença em pontos
percentuais também permanece disponível na comparação. Baseline zero ou
indisponível não permite calcular o aumento relativo e não sinaliza degradação.
Para métricas `error_rate`, mantém-se o limite configurável existente.

O sinal APM só é considerado desvio quando a janela atual contém mais de 100
spans e o `error_ratio` atual aumentou pelo menos 10 pontos percentuais sobre a
baseline. Os dois limites são estritos/conjuntivos: 100 spans não atende, e
atingir somente o delta da taxa também não basta. Sem baseline ou taxa atual
válida, não há desvio APM. Como o envio à LLM depende da detecção determinística,
um desvio APM que não satisfaz ambos os critérios não ativa a análise de
correlação por si só; outros sinais podem ativá-la segundo suas próprias regras.

Cada query de métricas e a query APM consultada são incluídas em
`gmud_correlation.signal_assessments` com a query executada e seu link Datadog.
Não há link de coleta de logs porque essa query não é executada enquanto a
coleta estiver desativada. Spans são agrupados numa página por janela. Se a
resposta indicar paginação, `collection_error` informa que há resultados
adicionais não coletados; o fluxo não busca páginas extras automaticamente.

As consultas de dependências feitas durante a preparação da investigação são
separadas dessas requisições de telemetria.
