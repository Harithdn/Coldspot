"""Coverage charts and dead-zone analytics for one survey."""

from __future__ import annotations

from typing import Any

from models.database import Survey
from services.coverage import analyze_survey
from services.scoring import (
    CoverageScoreConfig,
    category_distribution,
    category_labels,
    category_percentages,
    collect_locations,
    compute_coverage_score,
)
from services.signal_analyzer import (
    CATEGORY_INFO,
    CATEGORY_ORDER,
    SignalCategory,
    SignalThresholds,
)


def _poorest_locations(locations, limit: int = 10) -> list[dict[str, Any]]:
    ordered = sorted(locations, key=lambda location: (location.avg_dbm, -location.count))
    return [
        {
            "key": location.key,
            "label": location.label,
            "x": location.x,
            "y": location.y,
            "norm_x": location.norm_x,
            "norm_y": location.norm_y,
            "avg_dbm": location.avg_dbm,
            "min_dbm": location.min_dbm,
            "max_dbm": location.max_dbm,
            "count": location.count,
            "category": location.category.value,
            "category_label": CATEGORY_INFO[location.category].label,
        }
        for location in ordered[:limit]
    ]


def build_analytics_payload(
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig,
) -> dict[str, Any]:
    measurements = list(survey.measurements)
    locations = collect_locations(measurements, survey, thresholds)
    distribution = category_distribution(locations)
    percentages = category_percentages(locations)
    score = compute_coverage_score(survey, thresholds, config)
    analysis = analyze_survey(survey, thresholds)

    readings = [float(measurement.signal_dbm) for measurement in measurements]
    total = len(locations)
    weak_count = distribution[SignalCategory.WEAK.value]
    dead_count = distribution[SignalCategory.DEAD_ZONE.value]
    affected = weak_count + dead_count

    return {
        "survey": survey.to_dict(),
        "score": score.to_dict(),
        "statistics": {
            "average_dbm": round(sum(readings) / len(readings), 1) if readings else None,
            "min_dbm": min(readings) if readings else None,
            "max_dbm": max(readings) if readings else None,
            "total_measurements": len(measurements),
            "total_locations": total,
            "measured_area_percent": score.measured_area_percent,
        },
        "distribution": {
            "labels": [CATEGORY_INFO[category].label for category in CATEGORY_ORDER],
            "keys": [category.value for category in CATEGORY_ORDER],
            "counts": [distribution[category.value] for category in CATEGORY_ORDER],
            "percentages": [percentages[category.value] for category in CATEGORY_ORDER],
            "colors": [CATEGORY_INFO[category].color for category in CATEGORY_ORDER],
        },
        "dead_zone_analysis": {
            "dead_locations": dead_count,
            "weak_locations": weak_count,
            "affected_locations": affected,
            "affected_percent": round(affected / total * 100.0, 1) if total else 0.0,
            "dead_zone_areas": analysis.dead_zone_count,
            "isolated_dead_zones": analysis.isolated_dead_zone_count,
            "poorest_locations": _poorest_locations(locations),
        },
        "thresholds": thresholds.as_dict(),
        "category_labels": category_labels(),
    }


def empty_analytics_payload(survey: Survey) -> dict[str, Any]:
    return {
        "survey": survey.to_dict(),
        "score": None,
        "statistics": {
            "average_dbm": None,
            "min_dbm": None,
            "max_dbm": None,
            "total_measurements": 0,
            "total_locations": 0,
            "measured_area_percent": 0.0,
        },
        "distribution": {
            "labels": [CATEGORY_INFO[category].label for category in CATEGORY_ORDER],
            "keys": [category.value for category in CATEGORY_ORDER],
            "counts": [0 for _ in CATEGORY_ORDER],
            "percentages": [0.0 for _ in CATEGORY_ORDER],
            "colors": [CATEGORY_INFO[category].color for category in CATEGORY_ORDER],
        },
        "dead_zone_analysis": {
            "dead_locations": 0,
            "weak_locations": 0,
            "affected_locations": 0,
            "affected_percent": 0.0,
            "dead_zone_areas": 0,
            "isolated_dead_zones": 0,
            "poorest_locations": [],
        },
        "thresholds": {},
        "category_labels": category_labels(),
    }
