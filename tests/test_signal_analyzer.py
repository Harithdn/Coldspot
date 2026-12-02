"""Tests for the centralised signal-analysis module."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from services.signal_analyzer import (
    CATEGORY_INFO,
    DEFAULT_THRESHOLDS,
    SignalCategory,
    SignalThresholds,
    analyze_grid,
    average_signal,
    classify_signal,
    dbm_to_percent,
    is_dead_zone,
    is_weak,
    load_thresholds_from_env,
    percent_to_dbm,
)


def reading(x: int, y: int, dbm: float, minute: int = 0):
    """A stand-in for a Measurement row (keeps this module DB independent)."""
    return SimpleNamespace(
        x=x,
        y=y,
        signal_dbm=dbm,
        timestamp=datetime(2026, 1, 1, 12, minute),
        id=minute,
    )


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dbm, expected",
    [
        (-30, SignalCategory.EXCELLENT),
        (-49.9, SignalCategory.EXCELLENT),
        (-50, SignalCategory.EXCELLENT),  # boundary: ">=" excellent
        (-50.1, SignalCategory.GOOD),
        (-60, SignalCategory.GOOD),
        (-65, SignalCategory.GOOD),  # boundary belongs to the stronger band
        (-65.1, SignalCategory.FAIR),
        (-75, SignalCategory.FAIR),
        (-75.1, SignalCategory.WEAK),
        (-85, SignalCategory.WEAK),
        (-85.1, SignalCategory.DEAD_ZONE),
        (-100, SignalCategory.DEAD_ZONE),
    ],
)
def test_classify_signal_boundaries(dbm, expected):
    assert classify_signal(dbm) is expected


def test_default_thresholds_match_the_phase_one_specification():
    assert DEFAULT_THRESHOLDS.as_dict() == {
        "excellent_min": -50.0,
        "good_min": -65.0,
        "fair_min": -75.0,
        "weak_min": -85.0,
    }


def test_classification_uses_the_supplied_thresholds():
    thresholds = SignalThresholds(excellent_min=-40, good_min=-55, fair_min=-70, weak_min=-80)
    assert classify_signal(-45, thresholds) is SignalCategory.GOOD
    assert classify_signal(-39, thresholds) is SignalCategory.EXCELLENT
    assert classify_signal(-79, thresholds) is SignalCategory.WEAK
    assert classify_signal(-81, thresholds) is SignalCategory.DEAD_ZONE


def test_weak_and_dead_zone_helpers():
    assert is_weak(-80)
    assert not is_weak(-90)  # dead zones are reported separately
    assert is_dead_zone(-90)
    assert not is_dead_zone(-80)


@pytest.mark.parametrize("value", [None, "−60", True, float("nan"), float("inf")])
def test_classify_signal_rejects_non_numeric_values(value):
    with pytest.raises(TypeError):
        classify_signal(value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"excellent_min": -60, "good_min": -50},  # not descending
        {"weak_min": -50},  # weak above fair
        {"excellent_min": 10},  # positive dBm makes no sense
        {"good_min": "strong"},  # not a number
    ],
)
def test_invalid_thresholds_are_rejected(kwargs):
    with pytest.raises(ValueError):
        SignalThresholds(**kwargs)


def test_every_category_has_presentation_details():
    for category in SignalCategory:
        info = CATEGORY_INFO[category]
        assert info.label and info.color.startswith("#") and info.description


def test_threshold_range_text():
    assert DEFAULT_THRESHOLDS.range_text(SignalCategory.EXCELLENT) == "-50 dBm or higher"
    assert DEFAULT_THRESHOLDS.range_text(SignalCategory.GOOD) == "-65 to -50 dBm"
    assert DEFAULT_THRESHOLDS.range_text(SignalCategory.DEAD_ZONE) == "below -85 dBm"


# ---------------------------------------------------------------------------
# Thresholds from the environment
# ---------------------------------------------------------------------------


def test_thresholds_can_be_loaded_from_the_environment():
    thresholds = load_thresholds_from_env(
        {"COLDSPOT_EXCELLENT_MIN_DBM": "-45", "COLDSPOT_WEAK_MIN_DBM": "-90"}
    )
    assert thresholds.excellent_min == -45
    assert thresholds.good_min == -65  # untouched default
    assert thresholds.weak_min == -90


def test_empty_environment_keeps_the_defaults():
    assert load_thresholds_from_env({}) == DEFAULT_THRESHOLDS


def test_malformed_environment_threshold_is_reported():
    with pytest.raises(ValueError, match="COLDSPOT_GOOD_MIN_DBM"):
        load_thresholds_from_env({"COLDSPOT_GOOD_MIN_DBM": "strong"})


def test_inconsistent_environment_thresholds_are_reported():
    with pytest.raises(ValueError):
        load_thresholds_from_env({"COLDSPOT_EXCELLENT_MIN_DBM": "-90"})


# ---------------------------------------------------------------------------
# Percentage <-> dBm conversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "percent, expected",
    [(0, -100.0), (50, -75.0), (72, -64.0), (100, -50.0), (150, -50.0), (-10, -100.0)],
)
def test_percent_to_dbm(percent, expected):
    assert percent_to_dbm(percent) == expected


@pytest.mark.parametrize(
    "dbm, expected",
    [(-100, 0), (-75, 50), (-64, 72), (-50, 100), (-30, 100), (-120, 0)],
)
def test_dbm_to_percent(dbm, expected):
    assert dbm_to_percent(dbm) == expected


def test_conversions_are_inverse_for_whole_percentages():
    for percent in range(0, 101, 5):
        assert dbm_to_percent(percent_to_dbm(percent)) == percent


def test_conversion_rejects_non_numeric_input():
    with pytest.raises(TypeError):
        percent_to_dbm("72%")
    with pytest.raises(TypeError):
        dbm_to_percent(None)


# ---------------------------------------------------------------------------
# Averaging
# ---------------------------------------------------------------------------


def test_average_signal_of_several_readings():
    assert average_signal([-60, -70]) == -65
    assert average_signal([-60, -61, -62]) == -61
    assert average_signal([-70]) == -70


def test_average_signal_rounds_to_one_decimal():
    assert average_signal([-60.0, -61.0]) == -60.5
    assert average_signal([-60.2, -60.4]) == -60.3
    assert average_signal([-70.04, -70.04, -70.04]) == -70.0


def test_average_signal_of_nothing_is_none():
    assert average_signal([]) is None


def test_average_signal_rejects_non_numeric_readings():
    with pytest.raises(TypeError):
        average_signal([-60, None])
    with pytest.raises(TypeError):
        average_signal([-60, "weak"])


# ---------------------------------------------------------------------------
# Grid analysis and dead-zone detection
# ---------------------------------------------------------------------------


def test_empty_survey_has_no_weak_or_dead_cells():
    analysis = analyze_grid([], grid_width=4, grid_height=3)

    assert analysis.total_cells == 12
    assert analysis.measured_cell_count == 0
    assert analysis.empty_cell_count == 12
    assert analysis.weak_cells == []
    assert analysis.dead_cells == []
    assert analysis.dead_zones == ()
    for cell in analysis.cells.values():
        assert cell.is_empty
        assert cell.category is None
        assert cell.avg_dbm is None


def test_multiple_measurements_in_one_cell_are_averaged():
    analysis = analyze_grid(
        [reading(2, 3, -60, 0), reading(2, 3, -70, 1), reading(2, 3, -65, 2)],
        grid_width=5,
        grid_height=5,
    )
    cell = analysis.cells[(2, 3)]

    assert cell.count == 3
    assert cell.avg_dbm == -65
    assert cell.min_dbm == -70
    assert cell.max_dbm == -60
    assert cell.category is SignalCategory.GOOD
    assert analysis.measured_cell_count == 1


def test_measurements_in_a_cell_are_ordered_newest_first():
    analysis = analyze_grid(
        [reading(1, 1, -60, 0), reading(1, 1, -61, 5), reading(1, 1, -62, 2)],
        grid_width=2,
        grid_height=2,
    )
    minutes = [m.timestamp.minute for m in analysis.cells[(1, 1)].measurements]
    assert minutes == [5, 2, 0]


def test_weak_and_dead_cells_are_reported_separately():
    analysis = analyze_grid(
        [
            reading(1, 1, -40),  # excellent
            reading(2, 1, -80),  # weak
            reading(3, 1, -90),  # dead
            reading(4, 1, -95),  # dead
        ],
        grid_width=4,
        grid_height=1,
    )

    assert [(c.x, c.y) for c in analysis.weak_cells] == [(2, 1)]
    assert [(c.x, c.y) for c in analysis.dead_cells] == [(3, 1), (4, 1)]
    assert analysis.weak_cell_count == 1
    assert analysis.dead_cell_count == 2
    assert analysis.dead_zone_count == 1
    assert analysis.dead_zones[0].size == 2
    assert analysis.dead_zones[0].avg_dbm == -92.5


def test_cell_is_classified_by_its_average_not_by_single_readings():
    # One weak reading and one excellent reading average to "good".
    analysis = analyze_grid([reading(1, 1, -80), reading(1, 1, -40)], 2, 2)
    assert analysis.cells[(1, 1)].avg_dbm == -60
    assert analysis.cells[(1, 1)].category is SignalCategory.GOOD
    assert analysis.weak_cells == []
    assert analysis.dead_cells == []


def test_adjacent_dead_cells_form_one_zone():
    analysis = analyze_grid(
        [
            reading(1, 1, -90),
            reading(2, 1, -91),
            reading(1, 2, -92),
            reading(5, 5, -93),  # far away: its own zone
        ],
        grid_width=5,
        grid_height=5,
    )

    assert analysis.dead_zone_count == 2
    largest, isolated = analysis.dead_zones
    assert largest.cells == ((1, 1), (2, 1), (1, 2))
    assert largest.size == 3
    assert largest.isolated is False
    assert largest.avg_dbm == -91
    assert isolated.cells == ((5, 5),)
    assert isolated.isolated is True
    assert analysis.isolated_dead_zone_count == 1


def test_diagonal_dead_cells_are_not_merged():
    analysis = analyze_grid([reading(3, 3, -90), reading(4, 4, -90)], 5, 5)

    assert analysis.dead_zone_count == 2
    assert all(zone.isolated for zone in analysis.dead_zones)


def test_zones_are_numbered_largest_first():
    analysis = analyze_grid(
        [reading(1, 1, -90), reading(4, 4, -90), reading(5, 4, -90)], 5, 5
    )

    assert [zone.size for zone in analysis.dead_zones] == [2, 1]
    assert analysis.dead_zones[0].zone_id == 1
    assert analysis.dead_zones[0].cells == ((4, 4), (5, 4))


def test_dead_zone_detection_respects_custom_thresholds():
    measurements = [reading(1, 1, -80)]
    default_analysis = analyze_grid(measurements, 2, 2)
    strict = SignalThresholds(excellent_min=-50, good_min=-60, fair_min=-70, weak_min=-75)
    strict_analysis = analyze_grid(measurements, 2, 2, thresholds=strict)

    assert default_analysis.dead_zone_count == 0
    assert default_analysis.weak_cell_count == 1
    assert strict_analysis.dead_zone_count == 1
    assert strict_analysis.weak_cell_count == 0


def test_measurements_outside_the_grid_are_ignored():
    analysis = analyze_grid([reading(0, 1, -50), reading(6, 6, -50), reading(1, 1, -50)], 5, 5)
    assert analysis.measured_cell_count == 1
    assert analysis.cells[(1, 1)].count == 1


def test_grid_dimensions_must_be_positive():
    with pytest.raises(ValueError):
        analyze_grid([], grid_width=0, grid_height=5)
