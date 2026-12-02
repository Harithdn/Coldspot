"""Phase 2 tests: survey reports and PDF/CSV/JSON exports."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta

import pytest

from models.database import Measurement, Survey, db
from services.reports import (
    build_recommendations,
    build_report_context,
    measurements_csv,
    report_json,
)
from services.scoring import CoverageScoreConfig, compute_coverage_score
from services.signal_analyzer import DEFAULT_THRESHOLDS


@pytest.fixture
def report_survey(app, make_survey):
    survey_id = make_survey(
        name="Computer Lab",
        building="Engineering Block",
        floor=2,
        width=4,
        height=4,
    )
    base = datetime(2025, 5, 1, 10, 0, 0)
    with app.app_context():
        rows = [
            (1, 1, -45.0, "CampusNet", "AA:BB:CC:00:00:01", 36, 5180),
            (2, 1, -60.0, "CampusNet", "AA:BB:CC:00:00:01", 36, 5180),
            (3, 1, -72.0, "CampusNet", "AA:BB:CC:00:00:01", 36, 5180),
            (4, 1, -80.0, "CampusNet", "AA:BB:CC:00:00:01", 36, 5180),
            (4, 2, -90.0, "CampusNet", "AA:BB:CC:00:00:01", 36, 5180),
        ]
        for index, (x, y, dbm, ssid, bssid, channel, frequency) in enumerate(rows):
            db.session.add(
                Measurement(
                    survey_id=survey_id,
                    x=x,
                    y=y,
                    signal_dbm=dbm,
                    ssid=ssid,
                    bssid=bssid,
                    channel=channel,
                    frequency_mhz=frequency,
                    security="WPA2-Personal",
                    signal_percent=60,
                    signal_dbm_estimated=False,
                    timestamp=base + timedelta(hours=index),
                )
            )
        db.session.commit()
    return survey_id


def context_for(app, survey_id: int):
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        return survey, build_report_context(
            survey, DEFAULT_THRESHOLDS, CoverageScoreConfig(), app.config["UPLOAD_FOLDER"]
        )


# ---------------------------------------------------------------------------
# Report contents
# ---------------------------------------------------------------------------


def test_report_context_contains_every_requested_section(app, report_survey):
    survey, context = context_for(app, report_survey)

    assert context["survey"].name == "Computer Lab"
    assert context["score"].available is True
    assert context["score"].measurement_count == 5
    assert context["history"]["count"] == 5
    assert context["heatmap_png"].startswith(b"\x89PNG")
    assert context["weak_areas"], "weak and dead locations must be listed"
    assert [area.avg_dbm for area in context["weak_areas"]] == [-90.0, -80.0]
    assert context["analytics"]["distribution"]["counts"] == [1, 1, 1, 1, 1]
    assert context["explanation"]
    assert context["recommendations"]


def test_recommendations_are_based_on_measurements(app, report_survey):
    survey, context = context_for(app, report_survey)
    text = " ".join(context["recommendations"]).lower()

    assert "dead-zone" in text or "dead zone" in text
    assert "-90.0 dbm" in text
    assert "guarantee" in text or "verify" in text or "suggestion" in text
    # No promise that the change will definitely help.
    assert "will fix" not in text and "guaranteed improvement" not in text


def test_empty_survey_recommendations_ask_for_measurements(app, make_survey):
    with app.app_context():
        survey = db.session.get(Survey, make_survey())
        score = compute_coverage_score(survey, DEFAULT_THRESHOLDS)
        recommendations = build_recommendations(survey, score, DEFAULT_THRESHOLDS)

    assert "No measurements" in recommendations[0]


def test_no_dead_zone_recommendation_still_cautions(app, make_survey):
    survey_id = make_survey()
    with app.app_context():
        for index, dbm in enumerate([-40.0, -42.0, -44.0]):
            db.session.add(Measurement(survey_id=survey_id, x=index + 1, y=1, signal_dbm=dbm))
        db.session.commit()
        survey = db.session.get(Survey, survey_id)
        score = compute_coverage_score(survey, DEFAULT_THRESHOLDS)
        recommendations = " ".join(build_recommendations(survey, score, DEFAULT_THRESHOLDS))

    assert "No weak or dead-zone locations" in recommendations
    assert "does not guarantee" in recommendations


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def test_csv_export_contains_every_measurement(app, report_survey):
    with app.app_context():
        survey = db.session.get(Survey, report_survey)
        rows = list(csv.reader(io.StringIO(measurements_csv(survey))))

    header, *body = rows
    assert header[:6] == [
        "measurement_id",
        "survey_id",
        "survey_name",
        "timestamp",
        "grid_x",
        "grid_y",
    ]
    assert "signal_dbm" in header
    assert "frequency_mhz" in header
    assert len(body) == 5
    assert body[0][2] == "Computer Lab"
    assert body[0][header.index("signal_dbm")] == "-45.0"
    assert body[0][header.index("bssid")] == "AA:BB:CC:00:00:01"
    assert body[-1][header.index("signal_dbm")] == "-90.0"


def test_csv_export_of_an_empty_survey_has_only_the_header(app, make_survey):
    with app.app_context():
        survey = db.session.get(Survey, make_survey())
        rows = list(csv.reader(io.StringIO(measurements_csv(survey))))
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def test_json_export_contains_survey_score_and_measurements(app, report_survey):
    with app.app_context():
        survey = db.session.get(Survey, report_survey)
        payload = report_json(survey, DEFAULT_THRESHOLDS, CoverageScoreConfig())

    assert payload["application"] == "ColdSpot"
    assert payload["survey"]["name"] == "Computer Lab"
    assert payload["coverage_score"]["measurement_count"] == 5
    assert len(payload["measurements"]) == 5
    assert payload["measurements"][0]["ssid"] == "CampusNet"
    assert "application-defined metric" in payload["notice"]
    # The payload must be JSON serialisable as returned.
    assert json.loads(json.dumps(payload))["statistics"]["measurement_count"] == 5


def test_json_export_marks_missing_network_metadata(app, make_survey):
    survey_id = make_survey()
    with app.app_context():
        db.session.add(Measurement(survey_id=survey_id, x=1, y=1, signal_dbm=-60.0))
        db.session.commit()
        survey = db.session.get(Survey, survey_id)
        payload = report_json(survey, DEFAULT_THRESHOLDS, CoverageScoreConfig())

    assert payload["measurements"][0]["ssid"] is None
    assert payload["coverage_score"]["available"] is False


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def test_reports_page_lists_surveys(client, report_survey, app):
    html = client.get("/reports").get_data(as_text=True)
    assert "Computer Lab" in html
    assert f"/reports/{report_survey}" in html


def test_report_preview_renders_every_section(client, report_survey):
    html = client.get(f"/reports/{report_survey}").get_data(as_text=True)

    assert "Survey information" in html
    assert "Coverage summary" in html
    assert "Weak areas" in html
    assert "Historical analysis" in html
    assert "Recommendations" in html
    assert f"/reports/{report_survey}/heatmap.png" in html
    assert "engineering" in html.lower()


def test_report_preview_for_unknown_survey_redirects(client):
    response = client.get("/reports/9999", follow_redirects=True)
    assert response.status_code == 200
    assert b"no longer exists" in response.data


def test_report_heatmap_png_is_a_real_image(client, report_survey):
    response = client.get(f"/reports/{report_survey}/heatmap.png")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.data.startswith(b"\x89PNG")


def test_csv_download_has_attachment_headers(client, report_survey):
    response = client.get(f"/reports/{report_survey}/export.csv")

    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert "attachment" in response.headers["Content-Disposition"]
    assert "coldspot-Computer-Lab.csv" in response.headers["Content-Disposition"]
    assert b"signal_dbm" in response.data


def test_json_download_has_attachment_headers(client, report_survey):
    response = client.get(f"/reports/{report_survey}/export.json")

    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert "attachment" in response.headers["Content-Disposition"]
    payload = json.loads(response.data)
    assert payload["survey"]["id"] == report_survey


def test_pdf_download_is_a_valid_pdf(client, report_survey):
    response = client.get(f"/reports/{report_survey}/export.pdf")

    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.data.startswith(b"%PDF")
    assert response.data.rstrip().endswith(b"%%EOF")
    assert "attachment" in response.headers["Content-Disposition"]
    assert len(response.data) > 5_000


def test_exports_for_an_empty_survey_still_work(client, make_survey):
    survey_id = make_survey(name="Empty lab")

    assert client.get(f"/reports/{survey_id}").status_code == 200
    assert client.get(f"/reports/{survey_id}/export.csv").status_code == 200
    assert client.get(f"/reports/{survey_id}/export.json").status_code == 200
    pdf = client.get(f"/reports/{survey_id}/export.pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")


def test_exports_include_floorplan_locations(app, client, make_survey):
    survey_id = make_survey(
        mapping_mode="floorplan", floorplan_width_m=10, floorplan_height_m=10
    )
    with app.app_context():
        for nx, ny, dbm in ((0.1, 0.2, -55.0), (0.5, 0.5, -75.0), (0.9, 0.9, -90.0)):
            db.session.add(
                Measurement(
                    survey_id=survey_id,
                    x=1,
                    y=1,
                    norm_x=nx,
                    norm_y=ny,
                    signal_dbm=dbm,
                )
            )
        db.session.commit()

    payload = client.get(f"/reports/{survey_id}/export.json").get_json()
    assert payload["measurements"][0]["norm_x"] == pytest.approx(0.1)
    assert payload["measurements"][0]["location"] == "1.0 m, 2.0 m"

    csv_text = client.get(f"/reports/{survey_id}/export.csv").get_data(as_text=True)
    assert "normalized_x" in csv_text
