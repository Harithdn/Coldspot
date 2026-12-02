"""ColdSpot Coverage Score - an application-defined coverage metric.

The score is **not** an industry-standard Wi-Fi score.  It is calculated only
from measurements stored in a survey; empty grid cells never count as good
coverage.  The formula is intentionally simple and is shown in the UI:

1. Every measured location is represented by its average signal.
2. Three components are calculated in the range 0..1:

   ``signal_quality``
       The survey's mean location signal, normalized between the dead-zone
       threshold (0) and the excellent threshold (1).
   ``acceptable_coverage``
       Share of measured locations whose average is in the Fair band or
       better (acceptable signal).
   ``weak_concentration``
       Share of measured locations in the Weak or Dead Zone bands.  The
       component used in the score is ``1 - weak_concentration``.

3. The components are combined with configurable weights and a dead-zone
   penalty::

       base = (w_signal * signal_quality
               + w_coverage * acceptable_coverage
               + w_weak * (1 - weak_concentration)) / (w_signal + w_coverage + w_weak)
       score = 100 * base * (1 - dead_penalty * dead_zone_share)

The result is clamped to 0..100.  Surveys with too few measurements are
reported as unavailable; small samples are marked preliminary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from models.database import Measurement, Survey
from services.floorplan import format_position
from services.signal_analyzer import (
    CATEGORY_INFO,
    CATEGORY_ORDER,
    SignalCategory,
    SignalThresholds,
    classify_signal,
)

DEFAULT_WEIGHTS = {
    "signal_quality": 0.45,
    "acceptable_coverage": 0.35,
    "weak_concentration": 0.20,
}
DEFAULT_DEAD_PENALTY = 0.5
DEFAULT_MIN_MEASUREMENTS = 3
DEFAULT_MIN_LOCATIONS = 2
PRELIMINARY_MEASUREMENTS = 5
PRELIMINARY_LOCATIONS = 3


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class CoverageScoreConfig:
    """Tunable weights and sample-size rules for the coverage score."""

    signal_weight: float = DEFAULT_WEIGHTS["signal_quality"]
    coverage_weight: float = DEFAULT_WEIGHTS["acceptable_coverage"]
    weak_weight: float = DEFAULT_WEIGHTS["weak_concentration"]
    dead_penalty: float = DEFAULT_DEAD_PENALTY
    min_measurements: int = DEFAULT_MIN_MEASUREMENTS
    min_locations: int = DEFAULT_MIN_LOCATIONS

    def __post_init__(self) -> None:
        weights = (self.signal_weight, self.coverage_weight, self.weak_weight)
        if any(not isinstance(value, (int, float)) or value < 0 for value in weights):
            raise ValueError("Coverage score weights must be non-negative numbers.")
        if sum(weights) <= 0:
            raise ValueError("At least one coverage score weight must be positive.")
        if not 0.0 <= self.dead_penalty <= 1.0:
            raise ValueError("The dead-zone penalty must be between 0 and 1.")
        if self.min_measurements < 1 or self.min_locations < 1:
            raise ValueError("Minimum sample sizes must be positive.")

    @classmethod
    def from_mapping(cls, values: dict[str, Any] | None) -> CoverageScoreConfig:
        values = values or {}
        return cls(
            signal_weight=float(values.get("signal_quality", DEFAULT_WEIGHTS["signal_quality"])),
            coverage_weight=float(
                values.get("acceptable_coverage", DEFAULT_WEIGHTS["acceptable_coverage"])
            ),
            weak_weight=float(
                values.get("weak_concentration", DEFAULT_WEIGHTS["weak_concentration"])
            ),
            dead_penalty=float(values.get("dead_penalty", DEFAULT_DEAD_PENALTY)),
            min_measurements=int(values.get("min_measurements", DEFAULT_MIN_MEASUREMENTS)),
            min_locations=int(values.get("min_locations", DEFAULT_MIN_LOCATIONS)),
        )

    def as_dict(self) -> dict[str, float | int]:
        return {
            "signal_quality": self.signal_weight,
            "acceptable_coverage": self.coverage_weight,
            "weak_concentration": self.weak_weight,
            "dead_penalty": self.dead_penalty,
            "min_measurements": self.min_measurements,
            "min_locations": self.min_locations,
        }

    @property
    def weight_sum(self) -> float:
        return self.signal_weight + self.coverage_weight + self.weak_weight


@dataclass(frozen=True)
class LocationSummary:
    """All readings from one physical location, averaged."""

    key: str
    label: str
    x: int | None
    y: int | None
    norm_x: float | None
    norm_y: float | None
    count: int
    avg_dbm: float
    min_dbm: float
    max_dbm: float
    category: SignalCategory
    measurements: tuple[Measurement, ...] = ()

    @property
    def is_acceptable(self) -> bool:
        return self.category in (
            SignalCategory.EXCELLENT,
            SignalCategory.GOOD,
            SignalCategory.FAIR,
        )

    @property
    def is_weak(self) -> bool:
        return self.category is SignalCategory.WEAK

    @property
    def is_dead(self) -> bool:
        return self.category is SignalCategory.DEAD_ZONE


@dataclass(frozen=True)
class CoverageScore:
    """The score and every number that produced it."""

    score: float | None
    category_key: str
    category_label: str
    available: bool
    preliminary: bool
    reason: str | None
    measurement_count: int
    location_count: int
    average_dbm: float | None
    min_dbm: float | None
    max_dbm: float | None
    acceptable_percent: float
    weak_percent: float
    dead_percent: float
    weak_concentration_percent: float
    measured_area_percent: float
    signal_quality: float
    acceptable_fraction: float
    weak_concentration: float
    dead_fraction: float
    config: CoverageScoreConfig
    locations: tuple[LocationSummary, ...] = ()

    @property
    def quality_label(self) -> str:
        return self.category_label

    @property
    def badge_class(self) -> str:
        return f"score-badge--{self.category_key}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "category": self.category_key,
            "category_label": self.category_label,
            "available": self.available,
            "preliminary": self.preliminary,
            "reason": self.reason,
            "measurement_count": self.measurement_count,
            "location_count": self.location_count,
            "average_dbm": self.average_dbm,
            "min_dbm": self.min_dbm,
            "max_dbm": self.max_dbm,
            "acceptable_percent": self.acceptable_percent,
            "weak_percent": self.weak_percent,
            "dead_percent": self.dead_percent,
            "weak_concentration_percent": self.weak_concentration_percent,
            "measured_area_percent": self.measured_area_percent,
            "signal_quality": self.signal_quality,
            "acceptable_fraction": self.acceptable_fraction,
            "weak_concentration": self.weak_concentration,
            "dead_fraction": self.dead_fraction,
            "config": self.config.as_dict(),
        }


def _location_key(measurement: Measurement) -> tuple[str, str, int | None, int | None, float | None, float | None]:
    if measurement.has_normalized_position:
        nx = round(float(measurement.norm_x), 3)
        ny = round(float(measurement.norm_y), 3)
        return (f"point:{nx:.3f}:{ny:.3f}", "point", None, None, nx, ny)
    return (f"cell:{measurement.x}:{measurement.y}", "cell", measurement.x, measurement.y, None, None)


def collect_locations(
    measurements: Iterable[Measurement],
    survey: Survey,
    thresholds: SignalThresholds,
) -> list[LocationSummary]:
    """Group measurements into physical locations and average each one.

    In floor-plan mode, readings with normalized coordinates are grouped by
    their (rounded) position; older grid-only readings stay grouped by cell.
    In grid mode every reading is grouped by its grid cell.
    """
    grouped: dict[str, list[Measurement]] = {}
    for measurement in measurements:
        if survey.mapping_mode == "floorplan":
            key = _location_key(measurement)[0]
        else:
            key = f"cell:{measurement.x}:{measurement.y}"
        grouped.setdefault(key, []).append(measurement)

    locations: list[LocationSummary] = []
    for key, items in grouped.items():
        first = items[0]
        readings = [float(item.signal_dbm) for item in items]
        avg = round(sum(readings) / len(readings), 1)
        if survey.mapping_mode == "floorplan" and first.has_normalized_position:
            nx = round(float(first.norm_x), 3)
            ny = round(float(first.norm_y), 3)
            label = format_position(
                nx, ny, survey.floorplan_width_m, survey.floorplan_height_m
            )
            x = y = None
        else:
            nx = ny = None
            label = f"({first.x}, {first.y})"
            x, y = first.x, first.y
        locations.append(
            LocationSummary(
                key=key,
                label=label,
                x=x,
                y=y,
                norm_x=nx,
                norm_y=ny,
                count=len(items),
                avg_dbm=avg,
                min_dbm=min(readings),
                max_dbm=max(readings),
                category=classify_signal(avg, thresholds),
                measurements=tuple(items),
            )
        )

    locations.sort(key=lambda loc: (loc.y is None, loc.y or 0, loc.x or 0, loc.key))
    return locations


def coverage_quality(score: float) -> tuple[str, str]:
    """Return ``(key, label)`` for a 0-100 coverage score."""
    if score >= 85:
        return "excellent", "Excellent coverage"
    if score >= 70:
        return "good", "Good coverage"
    if score >= 55:
        return "fair", "Fair coverage"
    if score >= 40:
        return "weak", "Weak coverage"
    return "poor", "Poor coverage"


def compute_coverage_score(
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig | None = None,
    measurements: Iterable[Measurement] | None = None,
) -> CoverageScore:
    """Calculate the ColdSpot Coverage Score from stored measurements only.

    ``measurements`` may be a subset (for example one Wi-Fi network's
    readings) when comparing networks.  By default every survey measurement
    is used.
    """
    config = config or CoverageScoreConfig()
    measurements = list(survey.measurements if measurements is None else measurements)
    locations = collect_locations(measurements, survey, thresholds)
    measurement_count = len(measurements)
    location_count = len(locations)

    if not locations:
        return CoverageScore(
            score=None,
            category_key="unavailable",
            category_label="Score unavailable",
            available=False,
            preliminary=False,
            reason="No measurements have been recorded for this survey yet.",
            measurement_count=0,
            location_count=0,
            average_dbm=None,
            min_dbm=None,
            max_dbm=None,
            acceptable_percent=0.0,
            weak_percent=0.0,
            dead_percent=0.0,
            weak_concentration_percent=0.0,
            measured_area_percent=0.0,
            signal_quality=0.0,
            acceptable_fraction=0.0,
            weak_concentration=0.0,
            dead_fraction=0.0,
            config=config,
            locations=(),
        )

    averages = [location.avg_dbm for location in locations]
    average_dbm = round(sum(averages) / len(averages), 1)
    acceptable = sum(1 for location in locations if location.is_acceptable)
    weak = sum(1 for location in locations if location.is_weak)
    dead = sum(1 for location in locations if location.is_dead)
    weak_or_dead = weak + dead

    acceptable_fraction = acceptable / location_count
    weak_fraction = weak / location_count
    dead_fraction = dead / location_count
    weak_concentration = weak_or_dead / location_count

    signal_span = thresholds.excellent_min - thresholds.weak_min
    signal_quality = (
        _clamp((average_dbm - thresholds.weak_min) / signal_span)
        if signal_span > 0
        else 0.0
    )
    weighted = (
        config.signal_weight * signal_quality
        + config.coverage_weight * acceptable_fraction
        + config.weak_weight * (1.0 - weak_concentration)
    ) / config.weight_sum
    score = round(
        100.0 * _clamp(weighted) * (1.0 - config.dead_penalty * dead_fraction), 1
    )
    category_key, category_label = coverage_quality(score)

    enough_measurements = measurement_count >= config.min_measurements
    enough_locations = location_count >= config.min_locations
    available = enough_measurements and enough_locations
    preliminary = available and (
        measurement_count < PRELIMINARY_MEASUREMENTS
        or location_count < PRELIMINARY_LOCATIONS
    )
    reason = None
    if not available:
        reason = (
            f"At least {config.min_measurements} measurements at "
            f"{config.min_locations} different locations are needed for a score. "
            f"This survey has {measurement_count} measurement"
            f"{'' if measurement_count == 1 else 's'} at {location_count} location"
            f"{'' if location_count == 1 else 's'}."
        )
        category_key, category_label = "unavailable", "Score unavailable"
    elif preliminary:
        reason = (
            "Preliminary score: record more measurements and locations for a "
            "more reliable result."
        )

    measured_area_percent = 0.0
    if survey.total_cells:
        measured_area_percent = round(
            min(100.0, location_count / survey.total_cells * 100.0), 1
        )

    return CoverageScore(
        score=score if available else None,
        category_key=category_key,
        category_label=category_label,
        available=available,
        preliminary=preliminary,
        reason=reason,
        measurement_count=measurement_count,
        location_count=location_count,
        average_dbm=average_dbm,
        min_dbm=min(location.min_dbm for location in locations),
        max_dbm=max(location.max_dbm for location in locations),
        acceptable_percent=round(acceptable_fraction * 100.0, 1),
        weak_percent=round(weak_fraction * 100.0, 1),
        dead_percent=round(dead_fraction * 100.0, 1),
        weak_concentration_percent=round(weak_concentration * 100.0, 1),
        measured_area_percent=measured_area_percent,
        signal_quality=round(signal_quality, 4),
        acceptable_fraction=round(acceptable_fraction, 4),
        weak_concentration=round(weak_concentration, 4),
        dead_fraction=round(dead_fraction, 4),
        config=config,
        locations=tuple(locations),
    )


def score_explanation(score: CoverageScore, thresholds: SignalThresholds) -> list[str]:
    """Bullet-point explanation of a score, suitable for the UI and reports."""
    config = score.config
    return [
        "The ColdSpot Coverage Score is an application-defined metric, not an "
        "industry-standard Wi-Fi score.",
        f"Only measured locations are used ({score.location_count} location"
        f"{'' if score.location_count == 1 else 's'}); empty grid cells are not "
        "treated as strong coverage.",
        f"Signal quality component: {score.signal_quality:.2f} "
        f"(average {score.average_dbm:.1f} dBm normalized between "
        f"{thresholds.weak_min:g} and {thresholds.excellent_min:g} dBm)."
        if score.average_dbm is not None
        else "Signal quality component: no data.",
        f"Acceptable coverage component: {score.acceptable_fraction:.2f} "
        f"({score.acceptable_percent:.1f}% of measured locations are Fair or better).",
        f"Weak-signal concentration component: {1 - score.weak_concentration:.2f} "
        f"({score.weak_concentration_percent:.1f}% of locations are Weak or Dead Zone).",
        f"Weights: signal {config.signal_weight:g}, acceptable coverage "
        f"{config.coverage_weight:g}, weak-signal concentration {config.weak_weight:g} "
        f"(normalized to sum 1).",
        f"Dead-zone penalty: {config.dead_penalty:g} x {score.dead_fraction:.2f} "
        f"dead-zone share, applied as a multiplier.",
    ]


def category_distribution(
    locations: Iterable[LocationSummary],
) -> dict[str, int]:
    """Count locations in each signal category (all five keys are present)."""
    counts = {category.value: 0 for category in CATEGORY_ORDER}
    for location in locations:
        counts[location.category.value] += 1
    return counts


def category_percentages(
    locations: Iterable[LocationSummary],
) -> dict[str, float]:
    locations = list(locations)
    counts = category_distribution(locations)
    total = len(locations)
    if not total:
        return {key: 0.0 for key in counts}
    return {key: round(value / total * 100.0, 1) for key, value in counts.items()
}


def category_labels() -> dict[str, str]:
    return {category.value: CATEGORY_INFO[category].label for category in CATEGORY_ORDER}
