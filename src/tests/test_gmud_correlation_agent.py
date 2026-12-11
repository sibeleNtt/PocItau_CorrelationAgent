import sys
import unittest
from pathlib import Path
from types import ModuleType

codes_path = Path(__file__).resolve().parents[1] / "codes"
sys.path.insert(0, str(codes_path))

utils_package = ModuleType("utils")
utils_package.__path__ = [str(codes_path / "utils")]
llm_module = ModuleType("utils.llm")
llm_module.criar_bedrock_llm = lambda: None
sys.modules.setdefault("utils", utils_package)
sys.modules.setdefault("utils.llm", llm_module)

from agent.gmud_correlation_agent import (
    GmudCorrelationResult,
    SignalAssessment,
    correlate_degradation_with_gmud,
)


class _FakeStructuredLLM:
    def __init__(self) -> None:
        self.messages = None

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        self.messages = messages
        return GmudCorrelationResult(
            evaluated=True,
            correlation_detected=True,
            conclusion="RELATED",
            confidence=0.9,
            summary="A taxa passou de 1% para 4%, aumento de 3 p.p.",
            signal_assessments=[
                SignalAssessment(
                    signal="metrics",
                    related=True,
                    rationale="A taxa de erro aumentou.",
                ),
            ],
        )


class GmudCorrelationAgentTests(unittest.TestCase):
    def test_includes_query_urls_and_disabled_logs_without_llm(self) -> None:
        snapshot = {
            "datadog_queries": [
                {
                    "signal": "apm",
                    "query": "service:checkout env:prod",
                    "url": "https://app.datadoghq.com/apm/traces?query=...",
                },
            ],
            "logs_collection_status": (
                "coleta de logs desativada por tempo indeterminado"
            ),
        }

        result = correlate_degradation_with_gmud(
            gmud={},
            entities=[],
            comparison={"degraded": False},
            snapshot=snapshot,
        )

        self.assertEqual(
            [
                (
                    item.signal,
                    item.query,
                    item.datadog_url,
                    item.rationale,
                )
                for item in result.signal_assessments
            ],
            [
                (
                    "apm",
                    "service:checkout env:prod",
                    "https://app.datadoghq.com/apm/traces?query=...",
                    "Consulta Datadog executada para avaliação do sinal.",
                ),
                (
                    "logs",
                    None,
                    None,
                    "coleta de logs desativada por tempo indeterminado",
                ),
            ],
        )

    def test_attaches_each_query_and_url_to_signal_assessment(self) -> None:
        llm = _FakeStructuredLLM()
        snapshot = {
            "evidence": {"logs": [], "apm": []},
            "metrics": {},
            "datadog_queries": [
                {
                    "signal": "metrics",
                    "query": "avg:checkout.error_rate{env:prod}",
                    "url": "https://app.datadoghq.com/metric/explorer?...",
                },
                {
                    "signal": "apm",
                    "query": "service:checkout env:prod",
                    "url": "https://app.datadoghq.com/apm/traces?query=...",
                },
            ],
            "logs_collection_status": (
                "coleta de logs desativada por tempo indeterminado"
            ),
        }

        result = correlate_degradation_with_gmud(
            gmud={},
            entities=[],
            comparison={"degraded": True},
            snapshot=snapshot,
            llm=llm,
        )

        self.assertEqual(
            [
                (item.signal, item.query, item.datadog_url, item.rationale)
                for item in result.signal_assessments
            ],
            [
                (
                    "metrics",
                    "avg:checkout.error_rate{env:prod}",
                    "https://app.datadoghq.com/metric/explorer?...",
                    "A taxa de erro aumentou.",
                ),
                (
                    "apm",
                    "service:checkout env:prod",
                    "https://app.datadoghq.com/apm/traces?query=...",
                    "Consulta Datadog executada para avaliação do sinal.",
                ),
                (
                    "logs",
                    None,
                    None,
                    "coleta de logs desativada por tempo indeterminado",
                ),
            ],
        )
        self.assertIn(
            "taxas\nrecebidas estão em percentual",
            llm.messages[0][1],
        )
        self.assertIn("datadog_queries", llm.messages[1][1])
        self.assertIn("%", result.summary)


if __name__ == "__main__":
    unittest.main()
