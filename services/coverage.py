"""Survey-level helpers built on top of :mod:`services.signal_analyzer`.

The routes stay thin by asking this module for the numbers they display.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from models.database import Survey, db
from services.signal_analyzer import (
    CATEGORY_INFO,
    CATEGORY_ORDER,
    GridAnalysis,
    SignalThresholds,
    analyze_grid,
)


@dataclass(frozen=True)
class SurveyStats:
    """A survey together with the analysis of its measurements."""

    survey: Survey
    analysis: GridAnalysis

    @property
    def measurement_count(self) -> int:
        return len(self.survey.measurements)

    @property
    def measured_cell_count(self) -> int:
        return self.analysis.measured_cell_count

    @property
    def weak_cell_count(self) -> int:
        return self.analysis.weak_cell_count

    @property
    def dead_cell_count(self) -> int:
        return self.analysis.dead_cell_count

    @property
    def dead_zone_count(self) -> int:
        return self.analysis.dead_zone_count


def list_surveys() -> list[Survey]:
    """All surveys, newest first."""
    return db.session.scalars(
        db.select(Survey).order_by(Survey.created_at.desc(), Survey.id.desc())
    ).all()


def analyze_survey(survey: Survey, thresholds: SignalThresholds) -> GridAnalysis:
    """Analyse every measurement stored for one survey."""
    return analyze_grid(
        survey.measurements, survey.grid_width, survey.grid_height, thresholds
    )


def summarize_surveys(
    surveys: Iterable[Survey], thresholds: SignalThresholds
) -> list[SurveyStats]:
    """Analyse several surveys at once (used by the dashboard and survey list)."""
    return [
        SurveyStats(survey=survey, analysis=analyze_survey(survey, thresholds))
        for survey in surveys
    ]


def build_heatmap_payload(survey: Survey, analysis: GridAnalysis) -> dict[str, Any]:
    """JSON-ready description of a survey's grid for the heatmap script."""
    thresholds = analysis.thresholds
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

    cells = []
    for cell in analysis.cells.values():
        cells.append(
            {
                "x": cell.x,
                "y": cell.y,
                "count": cell.count,
                "avg_dbm": cell.avg_dbm,
                "min_dbm": cell.min_dbm,
                "max_dbm": cell.max_dbm,
                "category": cell.category.value if cell.category else None,
                "measurements": [m.to_dict() for m in cell.measurements],
            }
        )

    dead_zones = [
        {
            "zone_id": zone.zone_id,
            "cells": [{"x": x, "y": y} for x, y in zone.cells],
            "size": zone.size,
            "avg_dbm": zone.avg_dbm,
            "isolated": zone.isolated,
        }
        for zone in analysis.dead_zones
    ]

    weak_cells = [
        {"x": cell.x, "y": cell.y, "avg_dbm": cell.avg_dbm, "count": cell.count}
        for cell in analysis.weak_cells
    ]

    return {
        "survey": survey.to_dict(),
        "thresholds": thresholds.as_dict(),
        "categories": categories,
        "cells": cells,
        "summary": {
            "total_cells": analysis.total_cells,
            "measured_cells": analysis.measured_cell_count,
            "empty_cells": analysis.empty_cell_count,
            "weak_cells": analysis.weak_cell_count,
            "dead_cells": analysis.dead_cell_count,
            "dead_zones": analysis.dead_zone_count,
            "isolated_dead_zones": analysis.isolated_dead_zone_count,
        },
        "dead_zones": dead_zones,
        "weak_cells": weak_cells,
        "notes": [
            "Every coloured cell is the average of actual measurements taken "
            "there; empty cells stay grey and are never counted as coverage.",
            "Grid cells have no interpolated or simulated values.",
        ],
    }
