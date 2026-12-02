"""Tests for the Flask routes: dashboard, surveys, measurements and heatmap."""

from __future__ import annotations

import re

import pytest
from sqlalchemy.exc import OperationalError

from models.database import Measurement, Survey, db
from services.wifi_scanner import ErrorCode, WifiInfo

VALID_SURVEY_FORM = {
    "name": "Computer Lab",
    "building": "Engineering Block",
    "floor": "2",
    "grid_width": "5",
    "grid_height": "5",
}


@pytest.fixture(autouse=True)
def wifi(fake_wifi):
    """Every route test uses the fake Wi-Fi reader instead of the real one."""
    return fake_wifi


def stat_value(html: str, label: str) -> str:
    """Read the big number from one of the dashboard's stat cards."""
    match = re.search(
        r'<p class="stat-card__label">'
        + re.escape(label)
        + r"</p>\s*<p class=\"stat-card__value\">(.*?)</p>",
        html,
        re.S,
    )
    assert match, f"stat card {label!r} was not found"
    return match.group(1).strip()


def unavailable_wifi() -> WifiInfo:
    return WifiInfo(
        platform_name="Windows",
        source="netsh wlan show interfaces",
        error_code=ErrorCode.NOT_CONNECTED,
        error="Wi-Fi is not connected (interface state: disconnected). "
        "Connect to a Wi-Fi network and try again.",
    )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


def test_dashboard_shows_live_wifi_and_empty_states(client):
    response = client.get("/")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "CampusNet" in html
    assert "00:11:22:33:44:55" in html
    assert stat_value(html, "Connected network") == "CampusNet"
    assert stat_value(html, "Signal strength") == "-64 dBm"
    assert stat_value(html, "Signal quality") == "Good"
    assert stat_value(html, "Surveys") == "0"
    assert stat_value(html, "Measurements") == "0"
    assert stat_value(html, "Dead zones") == "0"
    assert "No surveys yet" in html
    assert "No dead zones have been detected" in html


def test_dashboard_marks_the_estimated_dbm_value(client):
    html = client.get("/").get_data(as_text=True)
    assert "estimated from the percentage" in html


def test_dashboard_explains_when_wifi_is_unavailable(client, wifi):
    wifi["info"] = unavailable_wifi()

    html = client.get("/").get_data(as_text=True)

    assert "Wi-Fi is not connected" in html
    assert stat_value(html, "Connected network") == "Not connected"
    assert stat_value(html, "Signal strength") == "No reading"
    assert stat_value(html, "Signal quality") == "No reading"


def test_dashboard_counts_surveys_measurements_and_dead_zones(
    client, make_survey, add_measurement
):
    lab = make_survey()
    add_measurement(lab, 1, 1, -40)
    add_measurement(lab, 2, 2, -80)  # weak
    add_measurement(lab, 3, 3, -90)  # dead
    add_measurement(lab, 4, 3, -91)  # dead, adjacent to (3, 3)
    library = make_survey(name="Library", building="Main Block", floor=1, width=3, height=3)
    add_measurement(library, 1, 1, -55)

    html = client.get("/").get_data(as_text=True)

    assert stat_value(html, "Surveys") == "2"
    assert stat_value(html, "Measurements") == "5"
    assert stat_value(html, "Dead zones") == "1"
    assert "Computer Lab" in html and "Library" in html
    assert "(3, 3), (4, 3)" in html  # the detected dead zone
    assert "2 dead-zone cells" in html
    assert "1 weak cell" in html


def test_unhandled_database_error_shows_a_friendly_page(app, client, monkeypatch):
    app.config["PROPAGATE_EXCEPTIONS"] = False

    def _fail():
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr("routes.dashboard.list_surveys", _fail)

    response = client.get("/")

    assert response.status_code == 500
    assert "database error" in response.get_data(as_text=True).lower()


# ---------------------------------------------------------------------------
# Surveys
# ---------------------------------------------------------------------------


def test_survey_list_is_empty_at_first(client):
    html = client.get("/surveys/").get_data(as_text=True)
    assert "No surveys yet" in html


def test_create_survey_page_is_rendered(client):
    response = client.get("/surveys/new")
    assert response.status_code == 200
    assert "Create a survey" in response.get_data(as_text=True)


def test_create_survey_stores_valid_input(app, client, survey_count):
    response = client.post("/surveys/new", data=VALID_SURVEY_FORM, follow_redirects=True)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert survey_count() == 1
    assert "created" in html

    with app.app_context():
        survey = db.session.scalar(db.select(Survey))
        assert survey.name == "Computer Lab"
        assert survey.building == "Engineering Block"
        assert survey.floor == 2
        assert (survey.grid_width, survey.grid_height) == (5, 5)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"name": ""}, "Survey name is required."),
        ({"building": ""}, "Building name is required."),
        ({"floor": "two"}, "Floor must be a whole number"),
        ({"grid_width": "0"}, "Grid width must be a whole number between 1 and 25."),
        ({"grid_height": "40"}, "Grid height must be a whole number between 1 and 25."),
    ],
)
def test_create_survey_rejects_invalid_input(client, survey_count, changes, message):
    response = client.post("/surveys/new", data={**VALID_SURVEY_FORM, **changes})
    html = response.get_data(as_text=True)

    assert response.status_code == 400
    assert message in html
    assert survey_count() == 0
    # The values the user typed are shown again.
    assert changes.get("name", VALID_SURVEY_FORM["name"]) in html


def test_survey_list_shows_statistics(client, make_survey, add_measurement):
    survey_id = make_survey()
    add_measurement(survey_id, 1, 1, -70)
    add_measurement(survey_id, 2, 2, -90)

    html = client.get("/surveys/").get_data(as_text=True)

    assert "Computer Lab" in html
    assert "Engineering Block" in html
    assert "Floor 2" in html
    assert "data-confirm-delete" in html


def test_delete_confirmation_page(client, make_survey, add_measurement):
    survey_id = make_survey()
    add_measurement(survey_id, 1, 1, -50)

    response = client.get(f"/surveys/{survey_id}/delete")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Delete survey?" in html
    assert "Computer Lab" in html
    assert "1 recorded measurement" in html


def test_delete_confirmation_for_unknown_survey_is_404(client):
    assert client.get("/surveys/999/delete").status_code == 404


def test_delete_survey_removes_its_measurements(
    client, make_survey, add_measurement, survey_count, measurement_count
):
    survey_id = make_survey()
    add_measurement(survey_id, 1, 1, -50)
    add_measurement(survey_id, 1, 1, -55)
    add_measurement(survey_id, 2, 2, -60)
    keep_id = make_survey(name="Library")
    add_measurement(keep_id, 1, 1, -45)

    response = client.post(f"/surveys/{survey_id}/delete", follow_redirects=True)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "deleted" in html
    assert survey_count() == 1
    assert measurement_count() == 1  # only the Library measurement remains
    assert "<strong>Computer Lab</strong>" not in html
    assert "<strong>Library</strong>" in html


def test_delete_unknown_survey_is_handled(client):
    response = client.post("/surveys/999/delete", follow_redirects=True)
    assert response.status_code == 200
    assert "no longer exists" in response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Recording measurements
# ---------------------------------------------------------------------------


def test_measure_page_without_surveys_explains_what_to_do(client):
    html = client.get("/measure").get_data(as_text=True)
    assert "No surveys yet" in html
    assert "Create a survey" in html


def test_measure_page_shows_the_grid_and_live_wifi(client, make_survey):
    survey_id = make_survey(width=3, height=2)

    html = client.get(f"/measure?survey_id={survey_id}").get_data(as_text=True)

    assert "data-grid-picker" in html
    assert html.count("data-cell ") == 6  # one button per cell of the 3 x 2 grid
    assert "CampusNet" in html
    assert "00:11:22:33:44:55" in html
    assert "192.168.1.25" in html
    assert "802.11ac" in html


def test_measure_page_preselects_a_valid_cell(client, make_survey):
    survey_id = make_survey()
    html = client.get(f"/measure?survey_id={survey_id}&x=2&y=3").get_data(as_text=True)
    assert re.search(r'id="x"[^>]*value="2"', html)
    assert re.search(r'id="y"[^>]*value="3"', html)


def test_measure_page_ignores_an_invalid_preselection(client, make_survey):
    survey_id = make_survey()
    html = client.get(f"/measure?survey_id={survey_id}&x=9&y=9").get_data(as_text=True)
    assert re.search(r'id="x"[^>]*value=""', html)
    assert re.search(r'id="y"[^>]*value=""', html)


def test_record_measurement_saves_the_live_reading(app, client, make_survey, measurement_count):
    survey_id = make_survey()

    response = client.post(
        "/measure", data={"survey_id": survey_id, "x": "2", "y": "3"}, follow_redirects=True
    )
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Recorded -64 dBm (72%) at cell (2, 3)" in html
    assert measurement_count() == 1

    with app.app_context():
        measurement = db.session.scalar(db.select(Measurement))
        assert measurement.survey_id == survey_id
        assert (measurement.x, measurement.y) == (2, 3)
        assert measurement.ssid == "CampusNet"
        assert measurement.bssid == "00:11:22:33:44:55"
        assert measurement.signal_dbm == -64.0
        assert measurement.signal_percent == 72
        assert measurement.signal_dbm_estimated is True
        assert measurement.channel == 149
        assert measurement.ip_address == "192.168.1.25"
        assert measurement.gateway == "192.168.1.1"
        assert measurement.timestamp is not None


def test_several_measurements_can_be_recorded_in_the_same_cell(
    app, client, make_survey, measurement_count, wifi
):
    survey_id = make_survey()
    form = {"survey_id": survey_id, "x": "2", "y": "3"}

    client.post("/measure", data=form)
    wifi["info"] = WifiInfo(
        available=True,
        connected=True,
        ssid="CampusNet",
        signal_percent=40,
        signal_dbm=-80.0,
        signal_dbm_estimated=True,
    )
    client.post("/measure", data=form)

    assert measurement_count() == 2
    with app.app_context():
        readings = db.session.scalars(
            db.select(Measurement).order_by(Measurement.id)
        ).all()
        assert [(m.x, m.y) for m in readings] == [(2, 3), (2, 3)]
        assert [m.signal_dbm for m in readings] == [-64.0, -80.0]


def test_nothing_is_recorded_when_wifi_is_unavailable(client, make_survey, measurement_count, wifi):
    survey_id = make_survey()
    wifi["info"] = unavailable_wifi()

    response = client.post(
        "/measure", data={"survey_id": survey_id, "x": "1", "y": "1"}, follow_redirects=True
    )
    html = response.get_data(as_text=True)

    assert "Wi-Fi is not connected" in html
    assert measurement_count() == 0


def test_nothing_is_recorded_when_the_signal_is_missing(
    client, make_survey, measurement_count, wifi
):
    survey_id = make_survey()
    wifi["info"] = WifiInfo(
        available=True,
        connected=True,
        ssid="CampusNet",
        error_code=ErrorCode.MISSING_SIGNAL,
        error="Connected to Wi-Fi, but the system did not report a signal strength.",
    )

    response = client.post(
        "/measure", data={"survey_id": survey_id, "x": "1", "y": "1"}, follow_redirects=True
    )

    assert "did not report a signal strength" in response.get_data(as_text=True)
    assert measurement_count() == 0


@pytest.mark.parametrize(
    "x, y, message",
    [
        ("0", "1", "Grid X coordinate must be between 1 and 5"),
        ("6", "1", "Grid X coordinate must be between 1 and 5"),
        ("1", "0", "Grid Y coordinate must be between 1 and 5"),
        ("1", "6", "Grid Y coordinate must be between 1 and 5"),
        ("a", "b", "must be a whole number"),
        ("2.5", "1", "must be a whole number"),
        ("", "", "must be a whole number"),
    ],
)
def test_record_rejects_invalid_grid_coordinates(
    client, make_survey, measurement_count, x, y, message
):
    survey_id = make_survey()

    response = client.post(
        "/measure", data={"survey_id": survey_id, "x": x, "y": y}, follow_redirects=True
    )

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert measurement_count() == 0


def test_record_requires_an_existing_survey(client, measurement_count):
    response = client.post(
        "/measure", data={"survey_id": "999", "x": "1", "y": "1"}, follow_redirects=True
    )

    assert "Select a survey before recording" in response.get_data(as_text=True)
    assert measurement_count() == 0


def test_database_error_while_recording_is_reported(
    client, make_survey, measurement_count, monkeypatch
):
    survey_id = make_survey()

    def _fail():
        raise OperationalError("INSERT", {}, Exception("disk is full"))

    monkeypatch.setattr(db.session, "commit", _fail)

    response = client.post(
        "/measure", data={"survey_id": survey_id, "x": "1", "y": "1"}, follow_redirects=True
    )

    assert "database error" in response.get_data(as_text=True)
    assert measurement_count() == 0


def test_recent_measurements_are_listed(client, make_survey, add_measurement):
    survey_id = make_survey()
    add_measurement(survey_id, 1, 1, -60.0)
    add_measurement(survey_id, 4, 2, -70.0, ssid="LabNet", channel=6)

    html = client.get(f"/measure?survey_id={survey_id}").get_data(as_text=True)

    assert "Recent measurements in Computer Lab" in html
    assert "LabNet" in html
    assert "(4, 2)" in html


def test_wifi_panel_fragment_can_be_refreshed(client, wifi):
    response = client.get("/wifi/panel")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "<html" not in html  # a fragment, not a whole page
    assert "CampusNet" in html
    assert "-64 dBm" in html

    wifi["info"] = unavailable_wifi()
    assert "Wi-Fi is not connected" in client.get("/wifi/panel").get_data(as_text=True)


# ---------------------------------------------------------------------------
# Heatmap and dead-zone detection
# ---------------------------------------------------------------------------


def test_heatmap_without_surveys_explains_what_to_do(client):
    html = client.get("/heatmap").get_data(as_text=True)
    assert "Nothing to map yet" in html


def test_heatmap_page_shows_the_grid_and_legend(client, make_survey):
    survey_id = make_survey(width=4, height=3)

    response = client.get(f"/heatmap?survey_id={survey_id}")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert f'data-heatmap-url="/api/surveys/{survey_id}/heatmap"' in html
    assert "Computer Lab" in html
    assert "Excellent" in html and "Dead Zone" in html
    assert "below -85 dBm" in html
    assert "No dead zones detected" in html
    assert "No weak cells detected" in html


def test_heatmap_page_falls_back_to_the_newest_survey(client, make_survey):
    make_survey(name="Old Lab")
    make_survey(name="New Lab")

    response = client.get("/heatmap?survey_id=999")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "does not exist" in html
    assert "New Lab" in html


def test_heatmap_page_lists_dead_zones_and_weak_cells(client, make_survey, add_measurement):
    survey_id = make_survey()
    add_measurement(survey_id, 3, 3, -90)
    add_measurement(survey_id, 4, 3, -92)
    add_measurement(survey_id, 1, 5, -80)

    html = client.get(f"/heatmap?survey_id={survey_id}").get_data(as_text=True)

    assert 'data-highlight-cells="3,3;4,3"' in html
    assert "(3, 3), (4, 3)" in html
    assert "(1, 5)" in html
    assert "-91.0 dBm" in html


def test_heatmap_data_averages_cells_and_detects_problem_areas(
    client, make_survey, add_measurement
):
    survey_id = make_survey(width=3, height=2)
    add_measurement(survey_id, 1, 1, -60)
    add_measurement(survey_id, 1, 1, -70)  # average -65 -> good
    add_measurement(survey_id, 2, 1, -80)  # weak
    add_measurement(survey_id, 3, 1, -95)  # dead
    add_measurement(survey_id, 3, 2, -90)  # dead, adjacent to (3, 1)

    response = client.get(f"/api/surveys/{survey_id}/heatmap")
    data = response.get_json()

    assert response.status_code == 200
    assert data["survey"]["name"] == "Computer Lab"
    assert data["survey"]["grid_width"] == 3
    assert len(data["cells"]) == 6

    cells = {(cell["x"], cell["y"]): cell for cell in data["cells"]}
    assert cells[(1, 1)]["count"] == 2
    assert cells[(1, 1)]["avg_dbm"] == -65
    assert cells[(1, 1)]["category"] == "good"
    assert len(cells[(1, 1)]["measurements"]) == 2
    assert cells[(2, 2)]["count"] == 0
    assert cells[(2, 2)]["category"] is None
    assert cells[(2, 2)]["measurements"] == []

    assert data["summary"] == {
        "total_cells": 6,
        "measured_cells": 4,
        "empty_cells": 2,
        "weak_cells": 1,
        "dead_cells": 2,
        "dead_zones": 1,
        "isolated_dead_zones": 0,
    }
    assert data["dead_zones"] == [
        {
            "zone_id": 1,
            "cells": [{"x": 3, "y": 1}, {"x": 3, "y": 2}],
            "size": 2,
            "avg_dbm": -92.5,
            "isolated": False,
        }
    ]
    assert data["weak_cells"] == [{"x": 2, "y": 1, "avg_dbm": -80, "count": 1}]
    assert data["categories"]["dead_zone"]["range"] == "below -85 dBm"
    assert data["categories"]["good"]["color"].startswith("#")


def test_heatmap_data_for_an_empty_survey(client, make_survey):
    survey_id = make_survey(width=2, height=2)

    data = client.get(f"/api/surveys/{survey_id}/heatmap").get_json()

    assert data["summary"]["measured_cells"] == 0
    assert data["summary"]["empty_cells"] == 4
    assert data["dead_zones"] == []
    assert data["weak_cells"] == []


def test_heatmap_data_for_an_unknown_survey(client):
    response = client.get("/api/surveys/999/heatmap")
    assert response.status_code == 404
    assert response.get_json() == {"error": "Survey not found."}


def test_heatmap_can_preselect_a_cell(client, make_survey):
    survey_id = make_survey()

    html = client.get(f"/heatmap?survey_id={survey_id}&cell=2,3").get_data(as_text=True)
    assert 'data-initial-cell="2,3"' in html

    html = client.get(f"/heatmap?survey_id={survey_id}&cell=9,9").get_data(as_text=True)
    assert "data-initial-cell" not in html


def test_unknown_page_returns_a_friendly_404(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert "Page not found" in response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# CSRF protection
# ---------------------------------------------------------------------------


def csrf_token_from(client, path: str) -> str:
    """Read the hidden token from the first form on a page."""
    html = client.get(path).get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, f"no CSRF token found on {path}"
    return match.group(1)


def test_every_form_carries_a_csrf_token(client, make_survey):
    survey_id = make_survey()
    for path in ("/surveys/new", f"/measure?survey_id={survey_id}", f"/surveys/{survey_id}/delete"):
        assert 'name="csrf_token"' in client.get(path).get_data(as_text=True)


def test_post_without_a_csrf_token_is_rejected(app, client, survey_count):
    app.config["CSRF_PROTECT"] = True

    response = client.post("/surveys/new", data=VALID_SURVEY_FORM)

    assert response.status_code == 400
    assert "not submitted from ColdSpot" in response.get_data(as_text=True)
    assert survey_count() == 0


def test_post_with_a_wrong_csrf_token_is_rejected(app, client, survey_count):
    app.config["CSRF_PROTECT"] = True
    client.get("/surveys/new")

    response = client.post("/surveys/new", data={**VALID_SURVEY_FORM, "csrf_token": "wrong"})

    assert response.status_code == 400
    assert survey_count() == 0


def test_post_with_the_csrf_token_is_accepted(app, client, survey_count):
    app.config["CSRF_PROTECT"] = True
    token = csrf_token_from(client, "/surveys/new")

    response = client.post("/surveys/new", data={**VALID_SURVEY_FORM, "csrf_token": token})

    assert response.status_code == 302
    assert survey_count() == 1


def test_delete_requires_a_csrf_token(app, client, make_survey, survey_count):
    survey_id = make_survey()
    app.config["CSRF_PROTECT"] = True
    token = csrf_token_from(client, f"/surveys/{survey_id}/delete")

    assert client.post(f"/surveys/{survey_id}/delete").status_code == 400
    assert survey_count() == 1

    response = client.post(f"/surveys/{survey_id}/delete", data={"csrf_token": token})
    assert response.status_code == 302
    assert survey_count() == 0


def test_recording_requires_a_csrf_token(app, client, make_survey, measurement_count):
    survey_id = make_survey()
    app.config["CSRF_PROTECT"] = True
    token = csrf_token_from(client, f"/measure?survey_id={survey_id}")
    form = {"survey_id": survey_id, "x": "1", "y": "1"}

    assert client.post("/measure", data=form).status_code == 400
    assert measurement_count() == 0

    assert client.post("/measure", data={**form, "csrf_token": token}).status_code == 302
    assert measurement_count() == 1


def test_csrf_token_from_another_browser_is_rejected(app, client, survey_count):
    app.config["CSRF_PROTECT"] = True
    stolen_token = csrf_token_from(client, "/surveys/new")
    other_browser = app.test_client()
    other_browser.get("/surveys/new")

    response = other_browser.post(
        "/surveys/new", data={**VALID_SURVEY_FORM, "csrf_token": stolen_token}
    )

    assert response.status_code == 400
    assert survey_count() == 0


def test_reading_pages_never_need_a_token(app, client, make_survey):
    survey_id = make_survey()
    app.config["CSRF_PROTECT"] = True

    for path in ("/", "/surveys/", "/heatmap", f"/measure?survey_id={survey_id}", "/wifi/panel"):
        assert client.get(path).status_code == 200
