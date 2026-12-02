"""Historical measurement filtering and statistics.

All charts are built from rows in the ``measurements`` table - nothing is
simulated or interpolated.  When there is no data (or only one reading) the
caller receives an explicit empty state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import mean, pstdev
from typing import Any, Iterable, Sequence

from models.database import Measurement, Survey, db
from services.scoring import collect_locations
from services.signal_analyzer import SignalThresholds

DATE_FORMAT = "%Y-%m-%d"
TIME_FORMAT = "%H:%M"
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


class HistoryFilterError(ValueError):
    """Raised when a history filter is malformed."""


@dataclass(frozen=True)
class HistoryFilters:
    """Validated filters from the history page's query string."""

    survey_id: int | None = None
    location: str | None = None
    ssid: str | None = None
    bssid: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    time_from: time | None = None
    time_to: time | None = None

    def as_query_args(self) -> dict[str, str]:
        values: dict[str, str] = {}
        if self.survey_id is not None:
            values["survey_id"] = str(self.survey_id)
        if self.location:
            values["location"] = self.location
        if self.ssid:
            values["ssid"] = self.ssid
        if self.bssid:
            values["bssid"] = self.bssid
        if self.date_from:
            values["date_from"] = self.date_from.strftime(DATE_FORMAT)
        if self.date_to:
            values["date_to"] = self.date_to.strftime(DATE_FORMAT)
        if self.time_from:
            values["time_from"] = self.time_from.strftime(TIME_FORMAT)
        if self.time_to:
            values["time_to"] = self.time_to.strftime(TIME_FORMAT)
        return values


def parse_date(value: Any, label: str) -> date | None:
    if value is None or not str(value).strip():
        return None
    try:
        return datetime.strptime(str(value).strip(), DATE_FORMAT).date()
    except ValueError as exc:
        raise HistoryFilterError(f"{label} must use the format YYYY-MM-DD.") from exc


def parse_time(value: Any, label: str) -> time | None:
    if value is None or not str(value).strip():
        return None
    try:
        return datetime.strptime(str(value).strip(), TIME_FORMAT).time()
    except ValueError as exc:
        raise HistoryFilterError(f"{label} must use the 24-hour format HH:MM.") from exc


def filters_from_mapping(mapping: Any) -> HistoryFilters:
    """Build validated filters from ``request.args`` or a plain dictionary."""
    date_from = parse_date(mapping.get("date_from"), "Start date")
    date_to = parse_date(mapping.get("date_to"), "End date")
    if date_from and date_to and date_from > date_to:
        raise HistoryFilterError("Start date must be on or before the end date.")

    time_from = parse_time(mapping.get("time_from"), "Start time")
    time_to = parse_time(mapping.get("time_to"), "End time")
    if time_from and time_to and time_from > time_to:
        raise HistoryFilterError("Start time must be on or before the end time.")

    survey_raw = mapping.get("survey_id")
    survey_id = None
    if survey_raw not in (None, ""):
        try:
            survey_id = int(survey_raw)
        except (TypeError, ValueError) as exc:
            raise HistoryFilterError("Survey must be a whole number.") from exc

    return HistoryFilters(
        survey_id=survey_id,
        location=(str(mapping.get("location") or "").strip() or None),
        ssid=(str(mapping.get("ssid") or "").strip() or None),
        bssid=(str(mapping.get("bssid") or "").strip() or None),
        date_from=date_from,
        date_to=date_to,
        time_from=time_from,
        time_to=time_to,
    )


def _location_condition(location: str):
    """SQL condition for a ``cell:x:y`` or ``point:nx:ny`` location key."""
    parts = location.split(":")
    try:
        if len(parts) == 3 and parts[0] == "cell":
            x, y = int(parts[1]), int(parts[2])
            return (Measurement.x == x) & (Measurement.y == y)
        if len(parts) == 3 and parts[0] == "point":
            nx, ny = float(parts[1]), float(parts[2])
            if not (0 <= nx <= 1 and 0 <= ny <= 1):
                raise ValueError
            # Locations are grouped to three decimal places.
            return (
                Measurement.norm_x.between(nx - 0.0005, nx + 0.0005)
                & Measurement.norm_y.between(ny - 0.0005, ny + 0.0005)
            )
    except ValueError as exc:
        raise HistoryFilterError("The selected location is not valid.") from exc
    raise HistoryFilterError("The selected location is not valid.")


def query_measurements(filters: HistoryFilters) -> list[Measurement]:
    """Return matching measurements, oldest first (chart-friendly order)."""
    query = db.select(Measurement)
    if filters.survey_id is not None:
        query = query.where(Measurement.survey_id == filters.survey_id)
    if filters.ssid:
        query = query.where(Measurement.ssid == filters.ssid)
    if filters.bssid:
        query = query.where(db.func.lower(Measurement.bssid) == filters.bssid.lower())
    if filters.location:
        query = query.where(_location_condition(filters.location))

    start = None
    end = None
    if filters.date_from:
        start = datetime.combine(filters.date_from, filters.time_from or time.min)
    elif filters.time_from:
        start = datetime.combine(datetime.min.date(), filters.time_from)
    if filters.date_to:
        end = datetime.combine(filters.date_to, filters.time_to or time.max)
    elif filters.time_to:
        end = datetime.combine(datetime.max.date(), filters.time_to)

    if start is not None and filters.date_from:
        query = query.where(Measurement.timestamp >= start)
    if end is not None and filters.date_to:
        query = query.where(Measurement.timestamp <= end)
    if filters.time_from and not filters.date_from:
        query = query.where(
            db.func.strftime("%H:%M", Measurement.timestamp)
            >= filters.time_from.strftime(TIME_FORMAT)
        )
    if filters.time_to and not filters.date_to:
        query = query.where(
            db.func.strftime("%H:%M", Measurement.timestamp)
            <= filters.time_to.strftime(TIME_FORMAT)
        )

    query = query.order_by(Measurement.timestamp.asc(), Measurement.id.asc())
    return list(db.session.scalars(query).all())


def signal_statistics(measurements: Sequence[Measurement]) -> dict[str, Any] | None:
    """Min, max, average and variation (population standard deviation)."""
    if not measurements:
        return None
    readings = [float(measurement.signal_dbm) for measurement in measurements]
    average = mean(readings)
    variation = pstdev(readings) if len(readings) > 1 else 0.0
    return {
        "count": len(readings),
        "min_dbm": round(min(readings), 1),
        "max_dbm": round(max(readings), 1),
        "avg_dbm": round(average, 1),
        "variation_dbm": round(variation, 2),
        "range_dbm": round(max(readings) - min(readings), 1),
        "first_timestamp": measurements[0].timestamp,
        "last_timestamp": measurements[-1].timestamp,
    }


def _sample_evenly(items: Sequence[Any], limit: int) -> list[Any]:
    """Pick at most ``limit`` actual items, preserving order and endpoints."""
    if limit < 1 or len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[-1]]
    indices = [
        round(index * (len(items) - 1) / (limit - 1)) for index in range(limit)
    ]
    # Rounding can repeat an index; keep the first occurrence of each.
    seen: set[int] = set()
    sampled = []
    for index in indices:
        if index not in seen:
            seen.add(index)
            sampled.append(items[index])
    return sampled


def _location_label(measurement: Measurement, survey: Survey | None) -> str:
    if measurement.has_normalized_position and survey is not None:
        from services.floorplan import format_position

        return format_position(
            measurement.norm_x,
            measurement.norm_y,
            survey.floorplan_width_m,
            survey.floorplan_height_m,
        )
    return f"({measurement.x}, {measurement.y})"


def time_series(
    measurements: Sequence[Measurement],
    survey: Survey | None = None,
    max_points: int = 1000,
    thresholds: SignalThresholds | None = None,
) -> dict[str, Any]:
    """Chart data for signal strength over time using actual readings."""
    from services.signal_analyzer import DEFAULT_THRESHOLDS, classify_signal

    thresholds = thresholds or DEFAULT_THRESHOLDS
    sampled = _sample_evenly(measurements, max_points)
    return {
        "labels": [m.timestamp.strftime(TIMESTAMP_FORMAT) for m in sampled],
        "values": [round(float(m.signal_dbm), 1) for m in sampled],
        "categories": [
            classify_signal(m.signal_dbm, thresholds).value for m in sampled
        ],
        "locations": [_location_label(m, survey) for m in sampled],
        "total": len(measurements),
        "shown": len(sampled),
    }


def location_options(
    survey: Survey, thresholds: SignalThresholds
) -> list[dict[str, Any]]:
    """Distinct measured locations for the filter drop-down."""
    locations = collect_locations(survey.measurements, survey, thresholds)
    return [
        {
            "key": location.key,
            "label": location.label,
            "count": location.count,
            "avg_dbm": location.avg_dbm,
        }
        for location in locations
    ]


def network_options(measurements: Iterable[Measurement]) -> dict[str, list[str]]:
    ssids = sorted({m.ssid for m in measurements if m.ssid})
    bssids = sorted({m.bssid for m in measurements if m.bssid})
    return {"ssids": ssids, "bssids": bssids}


def period_statistics(
    measurements: Sequence[Measurement],
    start: datetime | None,
    end: datetime | None,
) -> dict[str, Any] | None:
    selected = [
        measurement
        for measurement in measurements
        if (start is None or measurement.timestamp >= start)
        and (end is None or measurement.timestamp <= end)
    ]
    return signal_statistics(selected)


def build_period_comparison(
    measurements: Sequence[Measurement],
    period_a: tuple[datetime | None, datetime | None],
    period_b: tuple[datetime | None, datetime | None],
    max_points: int = 500,
) -> dict[str, Any]:
    """Compare two user-selected periods using actual measurements.

    Each series is plotted against its reading number within the period so
    periods with different timestamps remain comparable.
    """
    series = []
    for key, label, (start, end) in (
        ("a", "Period A", period_a),
        ("b", "Period B", period_b),
    ):
        selected = [
            m
            for m in measurements
            if (start is None or m.timestamp >= start)
            and (end is None or m.timestamp <= end)
        ]
        selected.sort(key=lambda m: (m.timestamp, m.id))
        sampled = _sample_evenly(selected, max_points)
        series.append(
            {
                "key": key,
                "label": label,
                "start": start.strftime(TIMESTAMP_FORMAT) if start else None,
                "end": end.strftime(TIMESTAMP_FORMAT) if end else None,
                "statistics": signal_statistics(selected),
                "points": [
                    {
                        "x": index + 1,
                        "y": round(float(m.signal_dbm), 1),
                        "timestamp": m.timestamp.strftime(TIMESTAMP_FORMAT),
                    }
                    for index, m in enumerate(sampled)
                ],
                "total": len(selected),
                "shown": len(sampled),
            }
        )
    return {"periods": series}


def parse_period(
    mapping: Any, prefix: str
) -> tuple[datetime | None, datetime | None]:
    """Read ``<prefix>_from`` / ``<prefix>_to`` dates (inclusive)."""
    start_date = parse_date(mapping.get(f"{prefix}_from"), f"{prefix.title()} start")
    end_date = parse_date(mapping.get(f"{prefix}_to"), f"{prefix.title()} end")
    if start_date and end_date and start_date > end_date:
        raise HistoryFilterError(
            f"{prefix.title()} start must be on or before its end date."
        )
    start = datetime.combine(start_date, time.min) if start_date else None
    end = datetime.combine(end_date, time.max) if end_date else None
    return start, end


def insufficient_history(measurements: Sequence[Measurement]) -> bool:
    """True when a history chart would not be meaningful."""
    return len(measurements) < 2


def duration_text(start: datetime | None, end: datetime | None) -> str:
    if not start or not end:
        return "-"
    delta: timedelta = end - start
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds} seconds"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minutes"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {minutes} min"
    days, hours = divmod(hours, 24)
    return f"{days} d {hours} h"


def variation_description(stats: dict[str, Any] | None) -> str:
    if not stats:
        return "No measurements match the selected filters."
    if stats["count"] < 2:
        return "Only one measurement matches, so signal variation cannot be calculated."
    return (
        f"Standard deviation {stats['variation_dbm']:.2f} dB across "
        f"{stats['count']} readings (range {stats['range_dbm']:.1f} dB)."
    )


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
