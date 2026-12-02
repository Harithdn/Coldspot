"""Floor-plan heatmap payload: measured points, router and image metadata."""

from __future__ import annotations

from typing import Any

from models.database import Measurement, Survey
from services.floorplan import format_position
from services.scoring import LocationSummary, collect_locations
from services.signal_analyzer import (
    CATEGORY_INFO,
    CATEGORY_ORDER,
    SignalThresholds,
)


def floorplan_points(
    survey: Survey, thresholds: SignalThresholds
) -> list[LocationSummary]:
    """Measured floor-plan locations (grid-only readings are excluded)."""
    measurements = [m for m in survey.measurements if m.has_normalized_position]
    return [
        location
        for location in collect_locations(measurements, survey, thresholds)
        if location.norm_x is not None and location.norm_y is not None
    ]


def build_floorplan_payload(
    survey: Survey,
    thresholds: SignalThresholds,
    image_url: str | None,
) -> dict[str, Any]:
    """JSON-ready description of a survey's floor-plan map."""
    points = floorplan_points(survey, thresholds)
    categories = {
        category.value: {
            "label": CATEGORY_INFO[category].label,
            "color": CATEGORY_INFO[category].color,
            "text_color": CATEGORY_INFO[category].text_color,
            "description": CATEGORY_INFO[category].description,
            "range": thresholds.range_text(category),
        }
        for category in CATEGORY_ORDER
    }
    return {
        "survey": survey.to_dict(),
        "floorplan": {
            "image_url": image_url,
            "has_image": survey.has_floorplan,
            "width_m": survey.floorplan_width_m,
            "height_m": survey.floorplan_height_m,
            "router": (
                {"x": survey.router_x, "y": survey.router_y}
                if survey.has_router
                else None
            ),
        },
        "thresholds": thresholds.as_dict(),
        "categories": categories,
        "points": [
            {
                "key": point.key,
                "label": point.label,
                "norm_x": point.norm_x,
                "norm_y": point.norm_y,
                "count": point.count,
                "avg_dbm": point.avg_dbm,
                "min_dbm": point.min_dbm,
                "max_dbm": point.max_dbm,
                "category": point.category.value,
                "measurements": [m.to_dict() for m in point.measurements],
            }
            for point in points
        ],
        "summary": {
            "measured_points": len(points),
            "total_measurements": sum(point.count for point in points),
            "weak_points": sum(1 for point in points if point.is_weak),
            "dead_points": sum(1 for point in points if point.is_dead),
            "acceptable_points": sum(1 for point in points if point.is_acceptable),
        },
        "notes": [
            "Points are actual measurements. The optional heat overlay between "
            "points is estimated with inverse distance weighting (IDW).",
            "Floor-plan positions are normalized (0-1), so they stay aligned "
            "when the image is resized.",
        ],
    }


def point_description(
    point: LocationSummary,
    width_m: float | None,
    height_m: float | None,
) -> str:
    return format_position(point.norm_x, point.norm_y, width_m, height_m)


def measurements_with_positions(survey: Survey) -> list[Measurement]:
    return [m for m in survey.measurements if m.has_normalized_position]
