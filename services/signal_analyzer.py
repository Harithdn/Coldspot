"""Centralised Wi-Fi signal analysis for ColdSpot.

Every part of the application that needs to answer "how strong is this
signal?" goes through this module, so the rules live in exactly one place:

* :func:`percent_to_dbm` / :func:`dbm_to_percent` - documented conversions.
* :class:`SignalThresholds` - the configurable quality limits.
* :func:`classify_signal` - turns a dBm value into a :class:`SignalCategory`.
* :func:`average_signal` - combines several readings from one location.
* :func:`analyze_grid` - per-cell summary, weak cells and dead zones.
"""

from __future__ import annotations

import math
import os
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from statistics import mean
from typing import Any


def _is_number(value: Any) -> bool:
    """True for finite ints/floats (booleans are rejected on purpose)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


# ---------------------------------------------------------------------------
# Quality categories
# ---------------------------------------------------------------------------


class SignalCategory(str, Enum):
    """Signal quality bands, ordered from strongest to weakest."""

    EXCELLENT = "excellent"
    GOOD = "good"
    FAIR = "fair"
    WEAK = "weak"
    DEAD_ZONE = "dead_zone"

    def __str__(self) -> str:  # keeps templates and JSON output readable
        return self.value


@dataclass(frozen=True)
class CategoryInfo:
    """Presentation details for one :class:`SignalCategory`."""

    label: str
    color: str
    text_color: str
    description: str


# Colours are defined here (not in CSS) so the heatmap, the legend and the
# badges can never drift apart.
CATEGORY_INFO: dict[SignalCategory, CategoryInfo] = {
    SignalCategory.EXCELLENT: CategoryInfo(
        label="Excellent",
        color="#15803d",
        text_color="#ffffff",
        description="Very strong signal. Reliable for video calls and large downloads.",
    ),
    SignalCategory.GOOD: CategoryInfo(
        label="Good",
        color="#4d7c0f",
        text_color="#ffffff",
        description="Strong signal. Comfortable for everyday browsing and streaming.",
    ),
    SignalCategory.FAIR: CategoryInfo(
        label="Fair",
        color="#eab308",
        text_color="#1f2937",
        description="Usable signal. Slower speeds are likely, especially through walls.",
    ),
    SignalCategory.WEAK: CategoryInfo(
        label="Weak",
        color="#ea580c",
        text_color="#ffffff",
        description="Poor signal. Expect drop-outs and very low throughput.",
    ),
    SignalCategory.DEAD_ZONE: CategoryInfo(
        label="Dead Zone",
        color="#b91c1c",
        text_color="#ffffff",
        description="Effectively no usable signal. Treat this location as a dead zone.",
    ),
}

#: Strongest first - the order used by legends and reports.
CATEGORY_ORDER: tuple[SignalCategory, ...] = (
    SignalCategory.EXCELLENT,
    SignalCategory.GOOD,
    SignalCategory.FAIR,
    SignalCategory.WEAK,
    SignalCategory.DEAD_ZONE,
)


# ---------------------------------------------------------------------------
# Configurable thresholds
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignalThresholds:
    """Lower bound (in dBm) of each quality band.

    A reading belongs to the first band whose minimum it reaches::

        >= excellent_min           -> Excellent
        >= good_min                -> Good
        >= fair_min                -> Fair
        >= weak_min                -> Weak
        <  weak_min                -> Dead zone

    With the defaults that gives Excellent >= -50, Good -65 to -50,
    Fair -75 to -65, Weak -85 to -75 and Dead zone below -85 dBm.
    """

    excellent_min: float = -50.0
    good_min: float = -65.0
    fair_min: float = -75.0
    weak_min: float = -85.0

    def __post_init__(self) -> None:
        values = (self.excellent_min, self.good_min, self.fair_min, self.weak_min)
        if not all(_is_number(value) for value in values):
            raise ValueError("Signal thresholds must be finite numbers.")
        if not (self.excellent_min > self.good_min > self.fair_min > self.weak_min):
            raise ValueError(
                "Signal thresholds must be in descending order "
                "(excellent > good > fair > weak)."
            )
        if self.excellent_min > 0:
            raise ValueError("Signal thresholds must be negative dBm values.")

    @property
    def dead_zone_below(self) -> float:
        """A cell is a dead zone when its average signal is below this value."""
        return self.weak_min

    def as_dict(self) -> dict[str, float]:
        return {
            "excellent_min": self.excellent_min,
            "good_min": self.good_min,
            "fair_min": self.fair_min,
            "weak_min": self.weak_min,
        }

    def range_text(self, category: SignalCategory) -> str:
        """Human readable dBm range for a category, e.g. ``-65 to -50 dBm``."""
        if category is SignalCategory.EXCELLENT:
            return f"{self.excellent_min:g} dBm or higher"
        if category is SignalCategory.GOOD:
            return f"{self.good_min:g} to {self.excellent_min:g} dBm"
        if category is SignalCategory.FAIR:
            return f"{self.fair_min:g} to {self.good_min:g} dBm"
        if category is SignalCategory.WEAK:
            return f"{self.weak_min:g} to {self.fair_min:g} dBm"
        return f"below {self.weak_min:g} dBm"


#: Used whenever a caller does not supply its own thresholds.
DEFAULT_THRESHOLDS = SignalThresholds()

#: Environment variables that override the defaults (see README).
THRESHOLD_ENV_KEYS: dict[str, str] = {
    "excellent_min": "COLDSPOT_EXCELLENT_MIN_DBM",
    "good_min": "COLDSPOT_GOOD_MIN_DBM",
    "fair_min": "COLDSPOT_FAIR_MIN_DBM",
    "weak_min": "COLDSPOT_WEAK_MIN_DBM",
}


def load_thresholds_from_env(environ: Mapping[str, str] | None = None) -> SignalThresholds:
    """Build :class:`SignalThresholds` from environment variables.

    Any variable that is not set keeps its default value.  A malformed or
    inconsistent configuration raises :class:`ValueError` so the problem is
    reported at start-up instead of producing misleading results later.
    """
    environ = os.environ if environ is None else environ
    values: dict[str, float] = {}
    for field_name, env_key in THRESHOLD_ENV_KEYS.items():
        raw = environ.get(env_key)
        if raw is None or not raw.strip():
            continue
        try:
            values[field_name] = float(raw)
        except ValueError as exc:
            raise ValueError(f"{env_key} must be a number, got {raw!r}.") from exc
    return SignalThresholds(**values)


# ---------------------------------------------------------------------------
# Conversion and classification
# ---------------------------------------------------------------------------


def percent_to_dbm(percent: float) -> float:
    """Approximate dBm for a 0-100 signal percentage.

    Windows reports signal quality as a percentage rather than as dBm.  The
    WLAN API documents that 0% corresponds to -100 dBm and 100% to -50 dBm,
    which gives the linear mapping::

        dBm = (percentage / 2) - 100

    The result is an *estimate*: the percentage originates from the wireless
    driver, so the true RSSI can differ by a few dB.  Values outside 0-100 are
    clamped to that range.
    """
    if not _is_number(percent):
        raise TypeError("Signal percentage must be a number.")
    clamped = min(100.0, max(0.0, float(percent)))
    return (clamped / 2.0) - 100.0


def dbm_to_percent(dbm: float) -> int:
    """Inverse of :func:`percent_to_dbm`, rounded to a whole percentage."""
    if not _is_number(dbm):
        raise TypeError("Signal strength must be a number.")
    percent = (float(dbm) + 100.0) * 2.0
    return int(round(min(100.0, max(0.0, percent))))


def classify_signal(dbm: float, thresholds: SignalThresholds | None = None) -> SignalCategory:
    """Return the quality category for a signal strength in dBm."""
    thresholds = thresholds or DEFAULT_THRESHOLDS
    if not _is_number(dbm):
        raise TypeError("Signal strength must be a number in dBm.")
    if dbm >= thresholds.excellent_min:
        return SignalCategory.EXCELLENT
    if dbm >= thresholds.good_min:
        return SignalCategory.GOOD
    if dbm >= thresholds.fair_min:
        return SignalCategory.FAIR
    if dbm >= thresholds.weak_min:
        return SignalCategory.WEAK
    return SignalCategory.DEAD_ZONE


def is_dead_zone(dbm: float, thresholds: SignalThresholds | None = None) -> bool:
    """True when the reading is below the configured dead-zone threshold."""
    return classify_signal(dbm, thresholds) is SignalCategory.DEAD_ZONE


def is_weak(dbm: float, thresholds: SignalThresholds | None = None) -> bool:
    """True for the "Weak" band only (dead zones are reported separately)."""
    return classify_signal(dbm, thresholds) is SignalCategory.WEAK


def average_signal(values: Iterable[float]) -> float | None:
    """Average a collection of dBm readings, rounded to one decimal place.

    Returns ``None`` when there is nothing to average, which is how empty
    grid cells are represented.
    """
    readings = list(values)
    if not readings:
        return None
    if not all(_is_number(value) for value in readings):
        raise TypeError("Signal readings must all be numbers in dBm.")
    return round(mean(readings), 1)


# ---------------------------------------------------------------------------
# Grid analysis and dead-zone detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CellSummary:
    """Everything known about one grid cell."""

    x: int
    y: int
    count: int
    avg_dbm: float | None
    min_dbm: float | None
    max_dbm: float | None
    category: SignalCategory | None
    measurements: tuple[Any, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.count == 0

    @property
    def is_dead(self) -> bool:
        return self.category is SignalCategory.DEAD_ZONE

    @property
    def is_weak(self) -> bool:
        return self.category is SignalCategory.WEAK

    @property
    def info(self) -> CategoryInfo | None:
        return CATEGORY_INFO[self.category] if self.category else None


@dataclass(frozen=True)
class DeadZone:
    """A group of dead-zone cells that touch each other.

    Cells are grouped only when they share an edge (up/down/left/right), so a
    zone never claims more area than the measurements support.  A single dead
    cell forms a zone of size 1 and is flagged as ``isolated``.
    """

    zone_id: int
    cells: tuple[tuple[int, int], ...]
    avg_dbm: float

    @property
    def size(self) -> int:
        return len(self.cells)

    @property
    def isolated(self) -> bool:
        return self.size == 1


@dataclass(frozen=True)
class GridAnalysis:
    """Result of :func:`analyze_grid` for one survey."""

    grid_width: int
    grid_height: int
    thresholds: SignalThresholds
    cells: Mapping[tuple[int, int], CellSummary]
    dead_zones: tuple[DeadZone, ...]

    @property
    def total_cells(self) -> int:
        return self.grid_width * self.grid_height

    @property
    def measured_cells(self) -> list[CellSummary]:
        return self._sorted(cell for cell in self.cells.values() if not cell.is_empty)

    @property
    def weak_cells(self) -> list[CellSummary]:
        return self._sorted(cell for cell in self.cells.values() if cell.is_weak)

    @property
    def dead_cells(self) -> list[CellSummary]:
        return self._sorted(cell for cell in self.cells.values() if cell.is_dead)

    @property
    def measured_cell_count(self) -> int:
        return sum(1 for cell in self.cells.values() if not cell.is_empty)

    @property
    def empty_cell_count(self) -> int:
        return self.total_cells - self.measured_cell_count

    @property
    def weak_cell_count(self) -> int:
        return len(self.weak_cells)

    @property
    def dead_cell_count(self) -> int:
        return len(self.dead_cells)

    @property
    def dead_zone_count(self) -> int:
        """Number of dead-zone areas (each area is one or more adjacent cells)."""
        return len(self.dead_zones)

    @property
    def isolated_dead_zone_count(self) -> int:
        return sum(1 for zone in self.dead_zones if zone.isolated)

    @staticmethod
    def _sorted(cells: Iterable[CellSummary]) -> list[CellSummary]:
        return sorted(cells, key=lambda cell: (cell.y, cell.x))


def _measurement_sort_key(measurement: Any) -> tuple[datetime, int]:
    """Newest first; tolerant of lightweight stand-ins used in tests."""
    return (
        getattr(measurement, "timestamp", None) or datetime.min,
        getattr(measurement, "id", None) or 0,
    )


def _group_dead_cells(dead_cells: Mapping[tuple[int, int], CellSummary]) -> list[DeadZone]:
    """Group dead cells into edge-connected areas using breadth-first search."""
    unvisited = set(dead_cells)
    groups: list[tuple[tuple[int, int], ...]] = []

    while unvisited:
        start = min(unvisited, key=lambda cell: (cell[1], cell[0]))
        unvisited.discard(start)
        queue = deque([start])
        component: list[tuple[int, int]] = []
        while queue:
            x, y = queue.popleft()
            component.append((x, y))
            for neighbour in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if neighbour in unvisited:
                    unvisited.discard(neighbour)
                    queue.append(neighbour)
        groups.append(tuple(sorted(component, key=lambda cell: (cell[1], cell[0]))))

    # Largest (then top-most, left-most) area first so zone 1 is the worst.
    groups.sort(key=lambda group: (-len(group), group[0][1], group[0][0]))

    return [
        DeadZone(
            zone_id=index,
            cells=group,
            avg_dbm=round(mean(dead_cells[cell].avg_dbm for cell in group), 1),
        )
        for index, group in enumerate(groups, start=1)
    ]


def analyze_grid(
    measurements: Sequence[Any],
    grid_width: int,
    grid_height: int,
    thresholds: SignalThresholds | None = None,
) -> GridAnalysis:
    """Summarise measurements per grid cell and detect weak/dead areas.

    ``measurements`` only needs ``x``, ``y`` and ``signal_dbm`` attributes
    (plus ``timestamp``/``id`` for ordering), which keeps this module
    independent of the database layer.  Several measurements in the same cell
    are averaged; coordinates outside the grid are ignored.
    """
    thresholds = thresholds or DEFAULT_THRESHOLDS
    if grid_width < 1 or grid_height < 1:
        raise ValueError("Grid dimensions must be positive whole numbers.")

    grouped: dict[tuple[int, int], list[Any]] = {}
    for measurement in measurements:
        x, y = measurement.x, measurement.y
        if not (1 <= x <= grid_width and 1 <= y <= grid_height):
            continue
        grouped.setdefault((x, y), []).append(measurement)

    cells: dict[tuple[int, int], CellSummary] = {}
    for y in range(1, grid_height + 1):
        for x in range(1, grid_width + 1):
            items = grouped.get((x, y), [])
            readings = [item.signal_dbm for item in items]
            avg_dbm = average_signal(readings)
            cells[(x, y)] = CellSummary(
                x=x,
                y=y,
                count=len(items),
                avg_dbm=avg_dbm,
                min_dbm=min(readings) if readings else None,
                max_dbm=max(readings) if readings else None,
                category=classify_signal(avg_dbm, thresholds) if avg_dbm is not None else None,
                measurements=tuple(sorted(items, key=_measurement_sort_key, reverse=True)),
            )

    dead = {key: cell for key, cell in cells.items() if cell.is_dead}
    return GridAnalysis(
        grid_width=grid_width,
        grid_height=grid_height,
        thresholds=thresholds,
        cells=cells,
        dead_zones=tuple(_group_dead_cells(dead)),
    )
