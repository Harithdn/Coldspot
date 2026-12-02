"""Phase 2 tests: the ColdSpot Coverage Score."""

from __future__ import annotations

import pytest

from models.database import Measurement, Survey, db
from services.scoring import (
    CoverageScoreConfig,
    category_distribution,
    category_percentages,
    collect_locations,
    compute_coverage_score,
    coverage_quality,
    score_explanation,
)
from services.signal_analyzer import DEFAULT_THRESHOLDS, SignalCategory


def add_readings(app, survey_id: int, readings, **overrides) -> None:
    with app.app_context():
        for index, dbm in enumerate(readings):
            x = overrides.get("x", index % 5 + 1)
            y = overrides.get("y", index // 5 + 1)
            values = {"x": x, "y": y}
            if "positions" in overrides:
                values["x"], values["y"] = overrides["positions"][index]
            db.session.add(
                Measurement(survey_id=survey_id, signal_dbm=dbm, **{**values, "ssid": "CampusNet"})
            )
        db.session.commit()


def score_for(app, survey_id: int, **kwargs):
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        return compute_coverage_score(survey, kwargs.pop("thresholds", DEFAULT_THRESHOLDS), **kwargs)


# ---------------------------------------------------------------------------
# Availability and edge cases
# ---------------------------------------------------------------------------


def test_score_is_unavailable_without_measurements(app, make_survey):
    survey_id = make_survey()
    score = score_for(app, survey_id)

    assert score.available is False
    assert score.score is None
    assert score.category_key == "unavailable"
    assert "No measurements" in score.reason
    assert score.average_dbm is None
    assert score.measurement_count == 0


def test_score_is_unavailable_for_a_single_measurement(app, make_survey):
    survey_id = make_survey()
    add_readings(app, survey_id, [-55.0])

    score = score_for(app, survey_id)
    assert score.available is False
    assert score.preliminary is False
    assert "1 measurement at 1 location" in score.reason
    # The measured numbers are still reported.
    assert score.average_dbm == -55.0
    assert score.acceptable_percent == 100.0


def test_score_needs_at_least_two_locations(app, make_survey):
    survey_id = make_survey()
    add_readings(app, survey_id, [-55.0, -60.0, -58.0], x=2, y=2)

    score = score_for(app, survey_id)
    assert score.available is False
    assert score.measurement_count == 3
    assert score.location_count == 1


def test_a_small_but_valid_sample_is_marked_preliminary(app, make_survey):
    survey_id = make_survey()
    add_readings(app, survey_id, [-55.0, -60.0, -70.0], positions=[(1, 1), (2, 2), (3, 3)])

    score = score_for(app, survey_id)
    assert score.available is True
    assert score.preliminary is True
    assert "Preliminary" in score.reason
    assert score.score is not None


def test_a_survey_without_dead_zones_still_scores(app, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-40.0, -45.0, -48.0, -42.0, -44.0, -46.0],
        positions=[(1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2)],
    )

    score = score_for(app, survey_id)
    assert score.available is True
    assert score.dead_percent == 0.0
    assert score.dead_fraction == 0.0
    assert score.score > 90
    assert score.category_label == "Excellent coverage"


def test_multiple_measurements_at_one_location_are_averaged(app, make_survey):
    survey_id = make_survey()
    add_readings(app, survey_id, [-80.0, -60.0], x=1, y=1)
    add_readings(app, survey_id, [-50.0], x=2, y=2)
    add_readings(app, survey_id, [-52.0], x=3, y=3)

    score = score_for(app, survey_id)
    assert score.location_count == 3
    assert score.measurement_count == 4
    # (1,1) averages to -70 dBm, which is in the Fair band.
    assert score.acceptable_percent == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# Formula
# ---------------------------------------------------------------------------


def test_perfect_signal_scores_one_hundred(app, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-30.0] * 6,
        positions=[(1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2)],
    )
    score = score_for(app, survey_id)
    assert score.score == 100.0
    assert score.signal_quality == 1.0
    assert score.acceptable_fraction == 1.0


def test_dead_zones_are_penalised_and_reduce_the_score(app, make_survey):
    survey_id = make_survey(width=4, height=4)
    readings = [-40.0, -42.0, -44.0, -46.0, -90.0, -92.0, -95.0, -93.0]
    add_readings(
        app,
        survey_id,
        readings,
        positions=[(1, 1), (2, 1), (3, 1), (4, 1), (1, 2), (2, 2), (3, 2), (4, 2)],
    )

    score = score_for(app, survey_id)
    assert score.available is True
    assert score.dead_percent == 50.0
    assert score.acceptable_percent == 50.0
    assert score.score < 60
    assert score.dead_fraction == 0.5


def test_empty_cells_are_not_counted_as_coverage(app, make_survey):
    """A 10 x 10 survey with 4 readings must not report 96% good coverage."""
    survey_id = make_survey(width=10, height=10)
    add_readings(
        app,
        survey_id,
        [-70.0] * 4,
        positions=[(1, 1), (2, 1), (1, 2), (2, 2)],
    )

    score = score_for(app, survey_id)
    assert score.location_count == 4
    assert score.measured_area_percent == 4.0
    # Coverage percentages are shares of *measured* locations only.
    assert score.acceptable_percent == 100.0


def test_weights_change_the_score_in_a_predictable_direction(app, make_survey):
    survey_id = make_survey(width=4, height=4)
    add_readings(
        app,
        survey_id,
        [-95.0, -95.0, -45.0, -45.0],
        positions=[(1, 1), (2, 1), (3, 1), (4, 1)],
    )

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        balanced = compute_coverage_score(survey, DEFAULT_THRESHOLDS)
        signal_heavy = compute_coverage_score(
            survey,
            DEFAULT_THRESHOLDS,
            CoverageScoreConfig(signal_weight=1.0, coverage_weight=0.0, weak_weight=0.0),
        )
        coverage_heavy = compute_coverage_score(
            survey,
            DEFAULT_THRESHOLDS,
            CoverageScoreConfig(signal_weight=0.0, coverage_weight=1.0, weak_weight=0.0),
        )

    assert signal_heavy.score != balanced.score
    assert coverage_heavy.score > signal_heavy.score


def test_thresholds_are_configurable():
    from services.signal_analyzer import SignalThresholds

    from services.signal_analyzer import classify_signal

    strict = SignalThresholds(excellent_min=-40, good_min=-50, fair_min=-60, weak_min=-70)
    assert strict.range_text(SignalCategory.WEAK) == "-70 to -60 dBm"
    assert classify_signal(-65, strict) is SignalCategory.WEAK
    assert classify_signal(-65, DEFAULT_THRESHOLDS) is SignalCategory.GOOD


@pytest.mark.parametrize(
    "score, key",
    [
        (100.0, "excellent"),
        (85.0, "excellent"),
        (70.0, "good"),
        (55.0, "fair"),
        (40.0, "weak"),
        (0.0, "poor"),
    ],
)
def test_quality_categories(score, key):
    assert coverage_quality(score)[0] == key


def test_score_config_rejects_invalid_values():
    with pytest.raises(ValueError):
        CoverageScoreConfig(signal_weight=-1)
    with pytest.raises(ValueError):
        CoverageScoreConfig(signal_weight=0, coverage_weight=0, weak_weight=0)
    with pytest.raises(ValueError):
        CoverageScoreConfig(dead_penalty=2)
    with pytest.raises(ValueError):
        CoverageScoreConfig(min_measurements=0)


def test_score_is_clamped_to_the_valid_range(app, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-10.0] * 6,
        positions=[(1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2)],
    )
    score = score_for(app, survey_id)
    assert 0.0 <= score.score <= 100.0


# ---------------------------------------------------------------------------
# Locations and categories
# ---------------------------------------------------------------------------


def test_locations_are_grouped_by_cell_in_grid_mode(app, make_survey):
    survey_id = make_survey()
    add_readings(app, survey_id, [-50.0, -60.0, -80.0], x=2, y=3)
    add_readings(app, survey_id, [-90.0], x=4, y=1)

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        locations = collect_locations(survey.measurements, survey, DEFAULT_THRESHOLDS)

    by_key = {location.key: location for location in locations}
    assert by_key["cell:2:3"].avg_dbm == pytest.approx(-63.3)
    assert by_key["cell:2:3"].count == 3
    assert by_key["cell:4:1"].is_dead is True


def test_locations_are_grouped_by_normalized_point_in_floorplan_mode(app, make_survey):
    survey_id = make_survey(
        mapping_mode="floorplan", floorplan_width_m=10, floorplan_height_m=10
    )
    with app.app_context():
        for dbm, x, y, nx, ny in (
            (-60.0, 1, 1, 0.25, 0.75),
            (-62.0, 1, 1, 0.25, 0.75),
            (-50.0, 3, 3, 0.9, 0.1),
        ):
            db.session.add(
                Measurement(
                    survey_id=survey_id,
                    x=x,
                    y=y,
                    norm_x=nx,
                    norm_y=ny,
                    signal_dbm=dbm,
                    ssid="CampusNet",
                )
            )
        db.session.commit()

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        locations = collect_locations(survey.measurements, survey, DEFAULT_THRESHOLDS)

    assert len(locations) == 2
    assert {location.key for location in locations} == {"point:0.250:0.750", "point:0.900:0.100"}
    assert any(location.label == "2.5 m, 7.5 m" for location in locations)


def test_category_distribution_and_percentages(app, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-45.0, -60.0, -70.0, -80.0, -95.0],
        positions=[(1, 1), (2, 1), (3, 1), (4, 1), (5, 1)],
    )

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        locations = collect_locations(survey.measurements, survey, DEFAULT_THRESHOLDS)

    distribution = category_distribution(locations)
    assert distribution == {
        "excellent": 1,
        "good": 1,
        "fair": 1,
        "weak": 1,
        "dead_zone": 1,
    }
    percentages = category_percentages(locations)
    assert all(value == 20.0 for value in percentages.values())


def test_explanation_mentions_it_is_an_application_metric(app, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-55.0, -60.0, -70.0],
        positions=[(1, 1), (2, 2), (3, 3)],
    )
    score = score_for(app, survey_id)
    explanation = " ".join(score_explanation(score, DEFAULT_THRESHOLDS))

    assert "application-defined metric" in explanation
    assert "not an industry-standard" in explanation
    assert "empty grid cells are not" in explanation
    assert "Acceptable coverage component" in explanation


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def test_score_api_returns_numbers_and_explanation(app, client, make_survey):
    survey_id = make_survey()
    add_readings(
        app,
        survey_id,
        [-55.0, -60.0, -70.0],
        positions=[(1, 1), (2, 2), (3, 3)],
    )

    payload = client.get(f"/api/surveys/{survey_id}/score").get_json()
    assert payload["score"]["available"] is True
    assert 0 <= payload["score"]["score"] <= 100
    assert payload["score"]["preliminary"] is True
    assert payload["explanation"]


def test_score_api_for_unknown_survey_is_404(client):
    assert client.get("/api/surveys/4321/score").status_code == 404


def test_heatmap_page_shows_the_score_and_unavailable_state(app, client, make_survey):
    empty = make_survey(name="Empty")
    html = client.get(f"/heatmap?survey_id={empty}").get_data(as_text=True)
    assert "ColdSpot Coverage Score" in html
    assert "Score unavailable" in html

    scored = make_survey(name="Scored")
    add_readings(
        app,
        scored,
        [-55.0, -60.0, -70.0],
        positions=[(1, 1), (2, 2), (3, 3)],
    )
    html = client.get(f"/heatmap?survey_id={scored}").get_data(as_text=True)
    assert "ColdSpot Coverage Score" in html
    assert "Acceptable signal" in html
    assert "(preliminary)" in html
    assert "Preliminary score" in html

    # Five readings at five locations are no longer preliminary.
    add_readings(app, scored, [-50.0, -52.0], positions=[(4, 4), (5, 5)])
    html = client.get(f"/heatmap?survey_id={scored}").get_data(as_text=True)
    assert "(preliminary)" not in html
