import os
from typing import Any


LATENCY_DELTA_PERCENT = float(os.getenv("DEGRADATION_LATENCY_PERCENT", "50"))
LATENCY_P95_MIN_MS = 500
APM_MIN_SPANS_EXCLUSIVE = 100
APM_ERROR_RATIO_DELTA_MIN_PERCENTAGE_POINTS = 10
LOGS_ERROR_RATIO_DELTA_MIN_PERCENT = 10
ERROR_RATE_DELTA_PERCENTAGE_POINTS = (
    float(os.getenv("DEGRADATION_ERROR_RATE_DELTA", "0.03")) * 100
)


def _delta_percent(before: Any, current: Any) -> float | None:
    if not isinstance(before, (int, float)) or not isinstance(current, (int, float)):
        return None
    if before == 0:
        return None
    return round((current - before) / abs(before) * 100, 2)


def compare_snapshot(
    baseline: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, Any]:
    changes = {}
    affected = []
    score = 0.0
    observable_sources = []
    for name, base_metric in baseline.get("metrics", {}).items():
        current_metric = current.get("metrics", {}).get(name, {})
        is_latency_metric = "latency" in name
        before = (
            (base_metric.get("p95") or {}).get("avg")
            if is_latency_metric
            else base_metric.get("avg")
        )
        after = (
            (current_metric.get("p95") or {}).get("avg")
            if is_latency_metric
            else current_metric.get("avg")
        )
        delta = _delta_percent(before, after)
        changes[name] = {
            "baseline": before,
            "current": after,
            "delta_percent": delta,
        }
        if "error_rate" in name:
            changes[name]["delta_percentage_points"] = (
                round(after - before, 2)
                if isinstance(before, (int, float))
                and isinstance(after, (int, float))
                else None
            )
        if delta is None:
            continue
        observable_sources.append(name)
        is_latency = (
            is_latency_metric
            and isinstance(after, (int, float))
            and after >= LATENCY_P95_MIN_MS
            and delta >= LATENCY_DELTA_PERCENT
        )
        if is_latency_metric:
            changes[name]["p95_minimum_ms"] = LATENCY_P95_MIN_MS
            changes[name]["p95_threshold_met"] = (
                isinstance(after, (int, float))
                and after >= LATENCY_P95_MIN_MS
            )
            changes[name]["delta_percent_threshold_met"] = (
                delta is not None and delta >= LATENCY_DELTA_PERCENT
            )
        error_delta = (
            after - before
            if "error_rate" in name
            and isinstance(before, (int, float))
            and isinstance(after, (int, float))
            else 0
        )
        is_error = (
            "error_rate" in name
            and error_delta >= ERROR_RATE_DELTA_PERCENTAGE_POINTS
        )
        if is_latency or is_error:
            affected.append(name)
            score = max(score, abs(delta))

    for source in ("logs", "apm"):
        before = baseline.get(source, {}).get("error_ratio")
        after = current.get(source, {}).get("error_ratio")
        delta = None
        change = {
            "baseline": before,
            "current": after,
            "delta_percentage_points": None,
        }
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            observable_sources.append(f"{source}.error_ratio")
            raw_delta = after - before
            delta = round(raw_delta, 2)
            if source == "logs":
                relative_delta = _delta_percent(before, after)
                relative_delta_met = (
                    before != 0
                    and (raw_delta / abs(before)) * 100
                    >= LOGS_ERROR_RATIO_DELTA_MIN_PERCENT
                )
                change.update({
                    "relative_delta_percent": relative_delta,
                    "minimum_relative_delta_percent": (
                        LOGS_ERROR_RATIO_DELTA_MIN_PERCENT
                    ),
                    "relative_delta_threshold_met": relative_delta_met,
                })
                is_degraded = relative_delta_met
            else:
                span_count = current.get("apm", {}).get("spans")
                enough_spans = (
                    isinstance(span_count, int)
                    and not isinstance(span_count, bool)
                    and span_count > APM_MIN_SPANS_EXCLUSIVE
                )
                enough_error_ratio_delta = (
                    raw_delta
                    >= APM_ERROR_RATIO_DELTA_MIN_PERCENTAGE_POINTS
                )
                change.update({
                    "current_spans": span_count,
                    "minimum_spans_exclusive": APM_MIN_SPANS_EXCLUSIVE,
                    "minimum_delta_percentage_points": (
                        APM_ERROR_RATIO_DELTA_MIN_PERCENTAGE_POINTS
                    ),
                    "spans_threshold_met": enough_spans,
                    "delta_threshold_met": enough_error_ratio_delta,
                })
                is_degraded = enough_spans and enough_error_ratio_delta
            if is_degraded:
                affected.append(f"{source}.error_ratio")
                score = max(score, delta)
        change["delta_percentage_points"] = delta
        changes[f"{source}.error_ratio"] = change
    return {
        "data_available": bool(observable_sources),
        "observable_sources": sorted(set(observable_sources)),
        "degraded": bool(affected),
        "severity_score": round(score, 2),
        "affected_metrics": sorted(set(affected)),
        "changes": changes,
    }


def analyze_trajectory(samples: list[dict[str, Any]]) -> dict[str, Any]:
    observable = [
        sample for sample in samples
        if sample.get("comparison", {}).get("data_available")
    ]
    degraded = [sample for sample in samples if sample.get("comparison", {}).get("degraded")]
    worst = max(
        degraded,
        key=lambda item: item.get("comparison", {}).get("severity_score", 0),
        default=None,
    )
    last_three = samples[-3:]
    persistent = bool(last_three) and sum(
        bool(item.get("comparison", {}).get("degraded")) for item in last_three
    ) >= max(1, len(last_three) - 1)
    recovered = bool(degraded) and bool(samples) and not samples[-1].get(
        "comparison", {}
    ).get("degraded")
    affected = sorted({
        metric
        for sample in degraded
        for metric in sample.get("comparison", {}).get("affected_metrics", [])
    })
    return {
        "conclusion": (
            "degraded" if degraded else "healthy" if observable else "inconclusive"
        ),
        "observable_steps": [item.get("step") for item in observable],
        "degradation_detected": bool(degraded),
        "degradation_start": degraded[0].get("sampled_at") if degraded else None,
        "first_degraded_step": degraded[0].get("step") if degraded else None,
        "degraded_steps": [item.get("step") for item in degraded],
        "worst_step": worst.get("step") if worst else None,
        "worst_severity_score": (
            worst.get("comparison", {}).get("severity_score") if worst else 0
        ),
        "affected_metrics": affected,
        "persistent": persistent,
        "recovered": recovered,
    }
