from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .correlation_common import StructuredLLM, invocar_estruturado


CorrelationConclusion = Literal[
    "RELATED",
    "POSSIBLY_RELATED",
    "UNRELATED",
    "INCONCLUSIVE",
    "NOT_EVALUATED",
]


class SignalAssessment(BaseModel):
    signal: Literal["logs", "metrics", "apm"]
    related: Optional[bool] = None
    rationale: str
    datadog_url: Optional[str] = None
    query: Optional[str] = None


class GmudCorrelationResult(BaseModel):
    evaluated: bool
    correlation_detected: bool
    conclusion: CorrelationConclusion
    confidence: float = Field(ge=0, le=1)
    summary: str
    evidences: list[str] = Field(default_factory=list, max_length=10)
    signal_assessments: list[SignalAssessment] = Field(default_factory=list)

SYSTEM_PROMPT = """
Você avalia se uma degradação já detectada por regras determinísticas é
tecnicamente compatível com uma GMUD. Compare apenas os dados fornecidos:
descrição, planos e entidades da mudança; deltas das métricas; amostras de logs;
e spans/APM. O mesmo serviço e a proximidade temporal são contexto, não prova de
causalidade. Não invente mensagens, componentes, dependências nem causalidade.
Use RELATED somente com evidência técnica convergente, POSSIBLY_RELATED quando
houver compatibilidade parcial, UNRELATED quando as evidências contradisserem a
mudança e INCONCLUSIVE quando faltarem evidências semânticas. Cite evidências
curtas presentes na entrada e retorne somente o schema solicitado. As taxas
recebidas estão em percentual: escreva taxas com o símbolo "%" e expresse
diferenças entre taxas em pontos percentuais ("p.p."), nunca como frações.
Para cada consulta Datadog recebida, inclua um item em signal_assessments com o
sinal, a query e a URL exatamente como fornecidos. Se a coleta de logs estiver
desativada, trate logs como evidência indisponível e não conclua que não houve
erros de log. Para latência, considere degradação somente quando o p95 atual
for de pelo menos 500 ms e tiver aumentado no mínimo 50% sobre o p95 da
baseline. As duas condições devem ser atendidas.
Para sinalizar desvio de APM e enviá-lo à análise, exija simultaneamente mais
de 100 spans na janela atual e aumento de pelo menos 10 pontos percentuais no
error_ratio em relação à baseline. Não considere o sinal APM degradado se
qualquer uma dessas condições falhar.
Para logs disponíveis, considere degradação somente se o error_ratio atual
aumentar pelo menos 10% em relação ao valor da baseline. Isso é um aumento
relativo, não uma diferença de 10 pontos percentuais. Se a coleta de logs
estiver desativada, trate logs como evidência indisponível.

REGRAS INVIOLÁVEIS:
- Retorne apenas texto em português, independente da linguagem da entrada.
"""

GMUD_FIELDS = (
    "number",
    "short_description",
    "description",
    "implementation_plan",
    "risk_impact_analysis",
    "backout_plan",
    "cmdb_ci",
    "service",
    "service_offering",
    "business_service",
    "u_plataform",
)


def _gmud_context(gmud: dict[str, Any]) -> dict[str, Any]:
    return {
        key: gmud[key]
        for key in GMUD_FIELDS
        if gmud.get(key) not in (None, "", [], {})
    }


def not_evaluated() -> GmudCorrelationResult:
    return GmudCorrelationResult(
        evaluated=False,
        correlation_detected=False,
        conclusion="NOT_EVALUATED",
        confidence=0,
        summary="Correlação com a GMUD não executada porque a janela não degradou.",
    )


def _include_query_assessments(
    result: GmudCorrelationResult,
    snapshot: dict[str, Any],
) -> GmudCorrelationResult:
    existing_by_signal = {}
    for assessment in result.signal_assessments:
        existing_by_signal.setdefault(assessment.signal, assessment)

    queries_by_identity = {
        (query["signal"], query["query"], query["url"]): query
        for query in snapshot.get("datadog_queries", [])
    }
    queries = list(queries_by_identity.values())
    query_assessments = [
        SignalAssessment(
            signal=query["signal"],
            related=(
                existing_by_signal[query["signal"]].related
                if query["signal"] in existing_by_signal
                else None
            ),
            rationale=(
                existing_by_signal[query["signal"]].rationale
                if query["signal"] in existing_by_signal
                else "Consulta Datadog executada para avaliação do sinal."
            ),
            datadog_url=query["url"],
            query=query["query"],
        )
        for query in queries
    ]
    query_signals = {query["signal"] for query in queries}
    remaining_assessments = [
        assessment
        for assessment in result.signal_assessments
        if assessment.signal not in query_signals
    ]
    if (
        snapshot.get("logs_collection_status")
        and "logs" not in query_signals
        and not any(item.signal == "logs" for item in remaining_assessments)
    ):
        remaining_assessments.append(SignalAssessment(
            signal="logs",
            rationale=str(snapshot["logs_collection_status"]),
        ))
    result.signal_assessments = query_assessments + remaining_assessments
    return result


def correlate_degradation_with_gmud(
    gmud: dict[str, Any],
    entities: list[dict[str, Any]],
    comparison: dict[str, Any],
    snapshot: dict[str, Any],
    llm: Optional[StructuredLLM] = None,
) -> GmudCorrelationResult:
    if not comparison.get("degraded"):
        return _include_query_assessments(not_evaluated(), snapshot)
    evidence = snapshot.get("evidence", {})
    payload = {
        "gmud": _gmud_context(gmud),
        "entities": entities,
        "deterministic_comparison": comparison,
        "telemetry_evidence": {
            "metrics": snapshot.get("metrics", {}),
            "logs": evidence.get("logs", []),
            "apm": evidence.get("apm", []),
            "logs_collection_status": snapshot.get("logs_collection_status"),
        },
        "datadog_queries": snapshot.get("datadog_queries", []),
        "window": snapshot.get("window"),
    }
    result = invocar_estruturado(
        SYSTEM_PROMPT, payload, GmudCorrelationResult, llm
    )
    return _include_query_assessments(result, snapshot)
