import unittest
from datetime import datetime, timedelta, timezone

from codes.investigation.snapshot_summary import (
    sanitize_entity_results,
    summarize_snapshot,
)
from codes.investigation.degradation_analyzer import compare_snapshot
from codes.investigation.windows import matching_reference_window


class MatchingReferenceWindowTests(unittest.TestCase):
    def test_uses_same_hour_on_day_before_gmud(self) -> None:
        implemented_at = datetime(2026, 11, 3, 22, tzinfo=timezone.utc)
        current_start = datetime(2026, 11, 4, 9, tzinfo=timezone.utc)
        current_end = datetime(2026, 11, 4, 10, tzinfo=timezone.utc)

        reference_start, reference_end = matching_reference_window(
            implemented_at, current_start, current_end
        )

        self.assertEqual(
            reference_start,
            datetime(2026, 11, 2, 9, tzinfo=timezone.utc),
        )
        self.assertEqual(
            reference_end,
            datetime(2026, 11, 2, 10, tzinfo=timezone.utc),
        )

    def test_matches_each_current_hour_to_the_fixed_reference_date(self) -> None:
        implemented_at = datetime(2026, 11, 3, 22, tzinfo=timezone.utc)

        for hour in (8, 9, 10, 23):
            with self.subTest(hour=hour):
                current_start = datetime(2026, 11, 5, hour, tzinfo=timezone.utc)
                current_end = current_start + timedelta(hours=1)

                reference_start, reference_end = matching_reference_window(
                    implemented_at, current_start, current_end
                )

                self.assertEqual(reference_start.date().isoformat(), "2026-11-02")
                self.assertEqual(reference_start.hour, hour)
                self.assertEqual(reference_end - reference_start, timedelta(hours=1))

    def test_preserves_duration_for_windows_crossing_midnight(self) -> None:
        implemented_at = datetime(2026, 11, 3, 22, tzinfo=timezone.utc)
        current_start = datetime(2026, 11, 4, 23, 30, tzinfo=timezone.utc)
        current_end = datetime(2026, 11, 5, 0, 30, tzinfo=timezone.utc)

        reference_start, reference_end = matching_reference_window(
            implemented_at, current_start, current_end
        )

        self.assertEqual(
            reference_start,
            datetime(2026, 11, 2, 23, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(
            reference_end,
            datetime(2026, 11, 3, 0, 30, tzinfo=timezone.utc),
        )

    def test_summary_excludes_raw_log_and_apm_evidence(self) -> None:
        snapshot = {
            "window": {"from": "a", "to": "b"},
            "metrics": {"latency": {"avg": 10, "latest": 12}},
            "logs": {
                "total": 2,
                "errors": 1,
                "error_ratio": 50.0,
                "collection_error": None,
            },
            "apm": {
                "spans": 3,
                "errors": 1,
                "error_ratio": 33.33,
                "collection_error": None,
            },
            "evidence": {"logs": [{"message": "raw"}], "apm": [{"trace": "raw"}]},
        }

        summary = summarize_snapshot(snapshot)

        self.assertEqual(summary["metrics"], snapshot["metrics"])
        self.assertEqual(summary["logs"]["error_ratio"], 50.0)
        self.assertEqual(summary["apm"]["spans"], 3)
        self.assertNotIn("evidence", summary)

    def test_sanitizes_legacy_raw_baseline_and_keeps_comparison(self) -> None:
        entity_result = {
            "baseline": {
                "metrics": {"latency": {"avg": 10}},
                "logs": {"total": 4, "errors": 1, "error_ratio": 25.0},
                "apm": {"spans": 2, "errors": 0, "error_ratio": 0},
                "evidence": {"logs": [{"message": "raw"}]},
            },
            "comparison": {"changes": {"latency": {"baseline": 10}}},
        }

        sanitized = sanitize_entity_results([entity_result])[0]

        self.assertNotIn("baseline", sanitized)
        self.assertNotIn("evidence", sanitized["baseline_summary"])
        self.assertEqual(sanitized["comparison"], entity_result["comparison"])

    def test_compares_error_rates_as_percentages_and_percentage_points(self) -> None:
        baseline = {
            "metrics": {
                "billing.error_rate": {"avg": 1.0},
            },
            "logs": {"error_ratio": 1.0},
            "apm": {"error_ratio": 1.0},
        }
        current = {
            "metrics": {
                "billing.error_rate": {"avg": 4.0},
            },
            "logs": {"error_ratio": 4.0},
            "apm": {"error_ratio": 4.0},
        }

        comparison = compare_snapshot(baseline, current)

        self.assertTrue(comparison["degraded"])
        self.assertEqual(
            comparison["changes"]["logs.error_ratio"]["delta_percentage_points"],
            3.0,
        )
        self.assertEqual(
            comparison["changes"]["logs.error_ratio"]["relative_delta_percent"],
            300.0,
        )
        self.assertTrue(
            comparison["changes"]["logs.error_ratio"][
                "relative_delta_threshold_met"
            ],
        )
        self.assertEqual(
            comparison["changes"]["billing.error_rate"]["delta_percent"],
            300.0,
        )

    def test_logs_degradation_requires_10_percent_relative_increase(self) -> None:
        cases = (
            (10.0, 10.99, False),
            (10.0, 11.0, True),
            (20.0, 22.0, True),
            (20.0, 21.99, False),
            (0.0, 1.0, False),
        )
        for baseline_ratio, current_ratio, expected_degraded in cases:
            with self.subTest(
                baseline_ratio=baseline_ratio,
                current_ratio=current_ratio,
            ):
                comparison = compare_snapshot(
                    {"logs": {"error_ratio": baseline_ratio}},
                    {"logs": {"error_ratio": current_ratio}},
                )

                self.assertEqual(comparison["degraded"], expected_degraded)
                logs_change = comparison["changes"]["logs.error_ratio"]
                self.assertEqual(
                    logs_change["relative_delta_threshold_met"],
                    expected_degraded,
                )

    def test_latency_requires_p95_at_least_500ms_and_50_percent_increase(self) -> None:
        cases = (
            (300.0, 500.0, True),
            (1000.0 / 3, 500.0, True),
            (300.0, 450.0, False),
            (400.0, 500.0, False),
            (0.0, 600.0, False),
        )
        for baseline_p95, current_p95, expected_degraded in cases:
            with self.subTest(
                baseline_p95=baseline_p95,
                current_p95=current_p95,
            ):
                baseline = {
                    "metrics": {
                        "checkout.latency_ms": {
                            "avg": 900.0,
                            "p95": {"avg": baseline_p95},
                        },
                    },
                }
                current = {
                    "metrics": {
                        "checkout.latency_ms": {
                            "avg": 1200.0,
                            "p95": {"avg": current_p95},
                        },
                    },
                }

                comparison = compare_snapshot(baseline, current)

                self.assertEqual(comparison["degraded"], expected_degraded)
                self.assertEqual(
                    comparison["changes"]["checkout.latency_ms"]["baseline"],
                    baseline_p95,
                )
                self.assertEqual(
                    comparison["changes"]["checkout.latency_ms"]["current"],
                    current_p95,
                )

    def test_latency_p95_thresholds_are_inclusive(self) -> None:
        comparison = compare_snapshot(
            {
                "metrics": {
                    "checkout.latency_ms": {"p95": {"avg": 250.0}},
                },
            },
            {
                "metrics": {
                    "checkout.latency_ms": {"p95": {"avg": 500.0}},
                },
            },
        )

        self.assertTrue(comparison["degraded"])
        self.assertEqual(
            comparison["changes"]["checkout.latency_ms"]["delta_percent"],
            100.0,
        )

    def test_latency_without_p95_is_not_marked_degraded(self) -> None:
        comparison = compare_snapshot(
            {"metrics": {"checkout.latency_ms": {"avg": 250.0}}},
            {"metrics": {"checkout.latency_ms": {"avg": 1000.0}}},
        )

        self.assertFalse(comparison["degraded"])

    def test_apm_requires_more_than_100_spans_and_10_percentage_points(self) -> None:
        cases = (
            (100, 1.0, 11.0, False),
            (101, 1.0, 11.0, True),
            (101, 1.0, 11.99, True),
            (101, 1.0, 10.99, False),
            (None, 1.0, 11.0, False),
        )
        for spans, baseline_ratio, current_ratio, expected_degraded in cases:
            with self.subTest(
                spans=spans,
                baseline_ratio=baseline_ratio,
                current_ratio=current_ratio,
            ):
                baseline = {"apm": {"error_ratio": baseline_ratio}}
                current = {
                    "apm": {
                        "spans": spans,
                        "error_ratio": current_ratio,
                    },
                }

                comparison = compare_snapshot(baseline, current)

                self.assertEqual(comparison["degraded"], expected_degraded)
                apm_change = comparison["changes"]["apm.error_ratio"]
                self.assertEqual(
                    apm_change["delta_percentage_points"],
                    round(current_ratio - baseline_ratio, 2),
                )
                self.assertEqual(
                    apm_change["spans_threshold_met"],
                    isinstance(spans, int) and spans > 100,
                )
                self.assertEqual(
                    apm_change["delta_threshold_met"],
                    current_ratio - baseline_ratio >= 10,
                )

    def test_apm_missing_baseline_error_ratio_is_not_degraded(self) -> None:
        comparison = compare_snapshot(
            {"apm": {"error_ratio": None}},
            {"apm": {"spans": 150, "error_ratio": 15.0}},
        )

        self.assertFalse(comparison["degraded"])
        self.assertIsNone(
            comparison["changes"]["apm.error_ratio"][
                "delta_percentage_points"
            ],
        )
