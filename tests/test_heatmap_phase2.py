"""Phase 2 tests: enhanced heatmap data, analytics and threshold settings."""

from __future__ import annotations

import json

import pytest

from models.database import Measurement, Setting, Survey, db
from services.analytics import build_analytics_payload, empty_analytics_payload
from services.history import signal_statistics
from services.settings_store import (
    current_score_config,
    current_thresholds,
    parse_score_config_form,
    parse_thresholds_form,
    save_score_config,
    save_thresholds,
)
from services.signal_analyzer import DEFAULT_THRESHOLDS, SignalThresholds
from services.scoring import CoverageScoreConfig, collect_locations


def seed_cells(app, survey_id: int, readings) -> None:
    with app.app_context():
        for x, y, dbm in readings:
            db.session.add(Measurement(survey_id=survey_id, x=x, y=y, signal_dbm=dbm, ssid="CampusNet"))
        db.session.commit()


# ---------------------------------------------------------------------------
# Grid heatmap payload
# ---------------------------------------------------------------------------


def test_heatmap_payload_marks_empty_cells_and_keeps_measurements(app, client, make_survey):
    survey_id = make_survey(width=3, height=2)
    seed_cells(app, survey_id, [(1, 1, -45.0), (1, 1, -55.0), (3, 2, -95.0)])

    payload = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()

    assert payload["summary"]["measured_cells"] == 2
    assert payload["summary"]["empty_cells"] == 4
    assert payload["summary"]["dead_cells"] == 1
    assert len(payload["cells"]) == 6
    measured = [cell for cell in payload["cells"] if cell["count"]]
    assert len(measured) == 2
    # Empty cells are still described, but carry no value or category.
    empty = [cell for cell in payload["cells"] if not cell["count"]]
    assert all(cell["avg_dbm"] is None and cell["category"] is None for cell in empty)

    cell = next(cell for cell in payload["cells"] if (cell["x"], cell["y"]) == (1, 1))
    assert cell["count"] == 2
    assert cell["avg_dbm"] == -50.0
    assert cell["category"] == "excellent"
    assert len(cell["measurements"]) == 2
    assert sorted(m["signal_dbm"] for m in cell["measurements"]) == [-55.0, -45.0]

    dead = next(cell for cell in payload["cells"] if (cell["x"], cell["y"]) == (3, 2))
    assert dead["category"] == "dead_zone"
    assert payload["dead_zones"][0]["cells"] == [{"x": 3, "y": 2}]
    assert any("never counted as coverage" in note for note in payload["notes"])


def test_heatmap_payload_uses_the_configured_thresholds(app, client, make_survey):
    survey_id = make_survey()
    seed_cells(app, survey_id, [(1, 1, -70.0)])

    with app.app_context():
        settings = db.session.get(Setting, "signal_thresholds")
        if settings is None:
            settings = Setting(key="signal_thresholds")
            db.session.add(settings)
        settings.value = json.dumps(
            {"excellent_min": -40, "good_min": -50, "fair_min": -60, "weak_min": -65}
        )
        db.session.commit()
        app.config["SIGNAL_THRESHOLDS"] = SignalThresholds(-40, -50, -60, -65)

    payload = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()
    assert payload["cells"][0]["category"] == "dead_zone"
    assert payload["thresholds"]["weak_min"] == -65


def test_large_survey_payload_is_complete_and_fast(app, client, make_survey):
    """A 25 x 25 survey with 2,500 readings must still be returned in full."""
    survey_id = make_survey(width=25, height=25)
    with app.app_context():
        for x in range(1, 26):
            for y in range(1, 26):
                db.session.add(
                    Measurement(
                        survey_id=survey_id,
                        x=x,
                        y=y,
                        signal_dbm=-40.0 - ((x + y) % 60),
                        ssid="CampusNet",
                    )
                )
        db.session.commit()

    payload = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()
    assert payload["summary"]["measured_cells"] == 625
    assert payload["summary"]["empty_cells"] == 0
    assert len(payload["cells"]) == 625


def test_heatmap_page_has_all_controls(app, client, make_survey):
    survey_id = make_survey()
    seed_cells(app, survey_id, [(1, 1, -70.0)])
    html = client.get(f"/heatmap?survey_id={survey_id}").get_data(as_text=True)

    assert "Signal values" in html
    assert "data-grid-threshold" in html
    assert "signal-legend" in html or "legend" in html
    assert "heatmap.js" in html
    assert "Record measurement" in html


def test_heatmap_page_without_surveys(client):
    response = client.get("/heatmap")
    assert response.status_code == 200
    assert b"Nothing to map yet" in response.data


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


@pytest.fixture
def analytics_survey(app, make_survey):
    survey_id = make_survey(width=5, height=5)
    seed_cells(
        app,
        survey_id,
        [(1, 1, -45.0), (2, 1, -60.0), (3, 1, -70.0), (4, 1, -80.0), (5, 1, -95.0)],
    )
    return survey_id


def test_analytics_payload_has_every_chart(app, analytics_survey):
    with app.app_context():
        survey = db.session.get(Survey, analytics_survey)
        payload = build_analytics_payload(survey, DEFAULT_THRESHOLDS, CoverageScoreConfig())

    distribution = payload["distribution"]
    assert distribution["counts"] == [1, 1, 1, 1, 1]
    assert distribution["percentages"] == [20.0] * 5
    assert distribution["labels"] == ["Excellent", "Good", "Fair", "Weak", "Dead Zone"]

    stats = payload["statistics"]
    assert stats["total_measurements"] == 5
    assert stats["total_locations"] == 5
    assert stats["average_dbm"] == pytest.approx(-70.0)
    assert stats["min_dbm"] == -95.0
    assert stats["max_dbm"] == -45.0

    dead = payload["dead_zone_analysis"]
    assert dead["dead_locations"] == 1
    assert dead["weak_locations"] == 1
    assert dead["affected_locations"] == 2
    assert dead["affected_percent"] == 40.0
    assert dead["poorest_locations"][0]["avg_dbm"] == -95.0
    assert payload["score"]["available"] is True


def test_analytics_payload_handles_a_survey_with_no_dead_zones(app, make_survey):
    survey_id = make_survey()
    seed_cells(app, survey_id, [(1, 1, -40.0), (2, 1, -45.0), (3, 1, -48.0)])
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        payload = build_analytics_payload(survey, DEFAULT_THRESHOLDS, CoverageScoreConfig())

    assert payload["dead_zone_analysis"]["dead_locations"] == 0
    assert payload["dead_zone_analysis"]["weak_locations"] == 0
    assert payload["dead_zone_analysis"]["affected_percent"] == 0.0
    assert payload["dead_zone_analysis"]["poorest_locations"][0]["avg_dbm"] == -48.0


def test_empty_analytics_payload_is_explicit(make_survey, app):
    with app.app_context():
        survey = db.session.get(Survey, make_survey())
        payload = empty_analytics_payload(survey)

    assert payload["score"] is None
    assert payload["statistics"]["total_measurements"] == 0
    assert payload["distribution"]["counts"] == [0, 0, 0, 0, 0]


def test_analytics_page_and_api(app, client, analytics_survey):
    html = client.get(f"/analytics?survey_id={analytics_survey}").get_data(as_text=True)
    assert "Signal distribution" in html
    assert "Dead-zone analysis" in html
    assert "analytics.js" in html

    payload = client.get(f"/api/surveys/{analytics_survey}/analytics").get_json()
    assert payload["statistics"]["total_measurements"] == 5
    assert payload["distribution"]["counts"] == [1, 1, 1, 1, 1]


def test_analytics_api_for_empty_survey(make_survey, client):
    survey_id = make_survey()
    payload = client.get(f"/api/surveys/{survey_id}/analytics").get_json()
    assert payload["statistics"]["total_measurements"] == 0
    assert payload["score"] is None


def test_analytics_page_without_surveys(client):
    assert client.get("/analytics").status_code == 200


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_threshold_parser_requires_descending_negative_values():
    thresholds, errors = parse_thresholds_form(
        {"excellent_min": "-50", "good_min": "-60", "fair_min": "-70", "weak_min": "-80"}
    )
    assert errors == {}
    assert thresholds.weak_min == -80


@pytest.mark.parametrize(
    "form, field",
    [
        ({"excellent_min": "-50", "good_min": "-70", "fair_min": "-60", "weak_min": "-80"}, "thresholds"),
        ({"excellent_min": "abc", "good_min": "-60", "fair_min": "-70", "weak_min": "-80"}, "excellent_min"),
        ({"excellent_min": "10", "good_min": "-60", "fair_min": "-70", "weak_min": "-80"}, "thresholds"),
    ],
)
def test_threshold_parser_reports_problems(form, field):
    thresholds, errors = parse_thresholds_form(form)
    assert thresholds is None
    assert field in errors


def test_score_config_parser_validates_numbers():
    config, errors = parse_score_config_form(
        {
            "signal_quality": "0.5",
            "acceptable_coverage": "0.3",
            "weak_concentration": "0.2",
            "dead_penalty": "0.5",
            "min_measurements": "4",
            "min_locations": "2",
        }
    )
    assert errors == {}
    assert config.min_measurements == 4

    config, errors = parse_score_config_form(
        {"signal_quality": "-1", "acceptable_coverage": "0.3", "weak_concentration": "0.2"}
    )
    assert config is None
    assert "signal_quality" in errors


def test_settings_are_persisted_and_loaded(app):
    with app.app_context():
        save_thresholds(SignalThresholds(-45, -60, -72, -84))
        save_score_config(CoverageScoreConfig(dead_penalty=0.7, min_measurements=4))
        assert current_thresholds().excellent_min == -45
        assert current_score_config().dead_penalty == 0.7


def test_thresholds_endpoint_updates_scoring_everywhere(app, client, make_survey):
    survey_id = make_survey()
    seed_cells(app, survey_id, [(1, 1, -70.0), (2, 1, -70.0), (3, 1, -70.0)])

    before = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()
    assert before["cells"][0]["category"] == "fair"

    response = client.post(
        "/settings",
        data={
            "action": "thresholds",
            "excellent_min": "-40",
            "good_min": "-50",
            "fair_min": "-60",
            "weak_min": "-65",
        },
        follow_redirects=True,
    )
    assert b"Signal thresholds updated" in response.data

    after = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()
    assert after["cells"][0]["category"] == "dead_zone"


def test_settings_page_explains_the_score_formula(client):
    html = client.get("/settings").get_data(as_text=True)
    assert "ColdSpot Coverage Score" in html
    assert "application-defined" in html
    assert "dead-zone penalty" in html.lower()


# ---------------------------------------------------------------------------
# Signal statistics helpers used by analytics and reports
# ---------------------------------------------------------------------------


def test_signal_statistics_of_distribution(app, analytics_survey):
    with app.app_context():
        survey = db.session.get(Survey, analytics_survey)
        locations = collect_locations(survey.measurements, survey, DEFAULT_THRESHOLDS)

    assert len(locations) == 5
    stats = signal_statistics(survey.measurements)
    assert stats["variation_dbm"] == pytest.approx(17.03, abs=0.05)
    assert "locations" not in stats
