"""Phase 2 tests: multiple Wi-Fi network comparison."""

from __future__ import annotations

import pytest

from models.database import Measurement, Survey, db
from services.networks import (
    compare_network_summaries,
    find_summary,
    group_measurements,
    identity_from_values,
    survey_network_summaries,
    target_matches_wifi,
)
from services.signal_analyzer import DEFAULT_THRESHOLDS
from services.scoring import CoverageScoreConfig
from services.wifi_scanner import NearbyNetwork, NetworkScanResult, WifiInfo

CAMPUS = ("CampusNet", "AA:BB:CC:00:00:01")
GUEST = ("GuestNet", "AA:BB:CC:00:00:02")


def add_network_readings(app, survey_id: int, positions, **overrides) -> None:
    with app.app_context():
        for x, y, dbm in positions:
            values = {
                "ssid": "CampusNet",
                "bssid": "AA:BB:CC:00:00:01",
                "channel": 149,
                "frequency_mhz": 5745,
                "security": "WPA2-Personal",
            }
            values.update(overrides)
            db.session.add(
                Measurement(
                    survey_id=survey_id, x=x, y=y, signal_dbm=dbm, **values
                )
            )
        db.session.commit()


@pytest.fixture
def compared_survey(app, make_survey):
    """One survey measured with two access points at overlapping locations."""
    survey_id = make_survey(width=4, height=4)
    add_network_readings(
        app,
        survey_id,
        [(1, 1, -50.0), (2, 1, -58.0), (3, 1, -66.0), (4, 1, -78.0)],
        ssid=CAMPUS[0],
        bssid=CAMPUS[1],
    )
    add_network_readings(
        app,
        survey_id,
        [(1, 1, -60.0), (2, 1, -70.0), (3, 1, -80.0), (4, 1, -88.0)],
        ssid=GUEST[0],
        bssid=GUEST[1],
        channel=6,
        frequency_mhz=2437,
        security="WPA2-Personal",
    )
    return survey_id


def summaries_for(app, survey_id: int):
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        return survey, survey_network_summaries(
            survey, DEFAULT_THRESHOLDS, CoverageScoreConfig()
        )


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def test_access_points_are_distinguished_by_bssid():
    first = identity_from_values("CampusNet", "AA:BB:CC:00:00:01")
    second = identity_from_values("CampusNet", "AA:BB:CC:00:00:02")

    assert first.key != second.key
    assert first.is_access_point_specific is True
    assert first.ssid == second.ssid == "CampusNet"


def test_missing_bssid_falls_back_to_an_ssid_level_identity():
    identity = identity_from_values("CampusNet", None)
    assert identity.key == "ssid:CampusNet"
    assert identity.is_access_point_specific is False
    assert "BSSID unavailable" in identity.description


def test_hidden_networks_still_get_an_identity():
    identity = identity_from_values(None, None)
    assert identity.key == "unknown"
    assert identity.label == "Hidden network"


# ---------------------------------------------------------------------------
# Summaries and comparison
# ---------------------------------------------------------------------------


def test_each_network_gets_its_own_summary(app, compared_survey):
    _, summaries = summaries_for(app, compared_survey)
    assert len(summaries) == 2

    campus = find_summary(summaries, f"bssid:{CAMPUS[1].lower()}")
    guest = find_summary(summaries, f"bssid:{GUEST[1].lower()}")

    assert campus.measurement_count == guest.measurement_count == 4
    assert campus.average_dbm == pytest.approx(-63.0)
    assert guest.average_dbm == pytest.approx(-74.5)
    assert campus.best_dbm == -50.0
    assert guest.worst_dbm == -88.0
    assert campus.channels == (149,)
    assert guest.channels == (6,)
    assert campus.acceptable_percent > guest.acceptable_percent


def test_comparison_uses_matched_locations(app, compared_survey):
    _, summaries = summaries_for(app, compared_survey)
    first = find_summary(summaries, f"bssid:{CAMPUS[1].lower()}")
    second = find_summary(summaries, f"bssid:{GUEST[1].lower()}")

    with app.app_context():
        survey = db.session.get(Survey, compared_survey)
        comparison = compare_network_summaries(first, second, survey)

    assert comparison["available"] is True
    assert comparison["location_overlap"] == "same"
    assert comparison["comparable"] is True
    assert len(comparison["matched"]) == 4
    assert comparison["first_better_locations"] == 4
    assert comparison["average_difference_dbm"] == pytest.approx(11.5)
    assert comparison["chart"]["matched_first"] == [-50.0, -58.0, -66.0, -78.0]


def test_comparison_flags_different_locations(app, make_survey):
    survey_id = make_survey(width=4, height=4)
    add_network_readings(
        app, survey_id, [(1, 1, -50.0), (2, 1, -55.0), (3, 1, -60.0)]
    )
    add_network_readings(
        app,
        survey_id,
        [(3, 4, -70.0), (4, 4, -75.0), (4, 3, -80.0)],
        ssid=GUEST[0],
        bssid=GUEST[1],
    )

    _, summaries = summaries_for(app, survey_id)
    first, second = summaries
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        comparison = compare_network_summaries(first, second, survey)

    assert comparison["location_overlap"] == "none"
    assert comparison["comparable"] is False
    assert comparison["matched"] == []
    assert any("different locations" in note for note in comparison["notes"])


def test_partial_overlap_is_reported(app, make_survey):
    survey_id = make_survey(width=4, height=4)
    add_network_readings(
        app, survey_id, [(1, 1, -50.0), (2, 1, -55.0), (3, 1, -60.0)]
    )
    add_network_readings(
        app, survey_id, [(1, 1, -60.0), (4, 4, -70.0)], ssid=GUEST[0], bssid=GUEST[1]
    )

    _, summaries = summaries_for(app, survey_id)
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        comparison = compare_network_summaries(summaries[0], summaries[1], survey)

    assert comparison["location_overlap"] == "partial"
    assert comparison["comparable"] is True
    assert len(comparison["matched"]) == 1
    assert comparison["first_only_locations"] == 2
    assert comparison["second_only_locations"] == 1


def test_ssid_only_networks_are_flagged(app, make_survey):
    survey_id = make_survey(width=4, height=4)
    add_network_readings(app, survey_id, [(1, 1, -50.0), (2, 1, -55.0)], bssid=None)
    add_network_readings(
        app, survey_id, [(1, 1, -60.0), (2, 1, -65.0)], ssid=GUEST[0], bssid=None
    )

    _, summaries = summaries_for(app, survey_id)
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        comparison = compare_network_summaries(summaries[0], summaries[1], survey)

    assert all(not summary.identity.is_access_point_specific for summary in summaries)
    assert any("identified by SSID only" in note for note in comparison["notes"])


def test_single_network_cannot_be_compared(app, compared_survey):
    _, summaries = summaries_for(app, compared_survey)
    with app.app_context():
        survey = db.session.get(Survey, compared_survey)
        comparison = compare_network_summaries(summaries[0], None, survey)

    assert comparison["available"] is False
    assert "Select two networks" in comparison["reason"]


def test_measurements_without_network_metadata_are_grouped_together(app, make_survey):
    survey_id = make_survey()
    add_network_readings(
        app, survey_id, [(1, 1, -50.0), (2, 1, -60.0), (3, 1, -62.0)], ssid=None, bssid=None
    )
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        groups = group_measurements(survey.measurements)

    assert list(groups) == ["unknown"]
    summary = survey_network_summaries(survey, DEFAULT_THRESHOLDS, CoverageScoreConfig())[0]
    assert summary.identity.label == "Hidden network"
    assert summary.score.available is True


# ---------------------------------------------------------------------------
# Recording for a selected network
# ---------------------------------------------------------------------------


def test_selected_network_must_match_the_current_connection():
    connected = WifiInfo(
        available=True, connected=True, ssid="CampusNet", bssid="aa:bb:cc:00:00:01",
        signal_dbm=-60.0,
    )
    assert target_matches_wifi(connected, None, None) == (True, None)
    assert target_matches_wifi(connected, "CampusNet", None) == (True, None)
    assert target_matches_wifi(connected, "CampusNet", "AA:BB:CC:00:00:01") == (True, None)

    ok, message = target_matches_wifi(connected, "GuestNet", None)
    assert ok is False and "Connect to the selected network" in message

    ok, message = target_matches_wifi(connected, None, "AA:BB:CC:00:00:02")
    assert ok is False and "not the selected" in message


def test_recording_for_a_selected_network_stores_that_bssid(
    app, client, make_survey, add_measurement, fake_wifi
):
    survey_id = make_survey()
    add_measurement(survey_id, x=1, y=1, signal_dbm=-40.0)

    response = client.post(
        "/measure",
        data={
            "survey_id": str(survey_id),
            "x": "2",
            "y": "2",
            "target_ssid": "CampusNet",
            "target_bssid": "00:11:22:33:44:55",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Recorded" in response.data

    with app.app_context():
        stored = db.session.scalars(db.select(Measurement).order_by(Measurement.id)).all()[-1]
        assert stored.bssid == "00:11:22:33:44:55"


def test_recording_is_refused_when_a_different_network_is_connected(
    app, client, make_survey, measurement_count, fake_wifi
):
    survey_id = make_survey()
    response = client.post(
        "/measure",
        data={
            "survey_id": str(survey_id),
            "x": "1",
            "y": "1",
            "target_bssid": "AA:BB:CC:00:00:09",
        },
        follow_redirects=True,
    )
    assert b"not the selected" in response.data
    assert measurement_count() == 0


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def test_networks_page_lists_and_compares_networks(app, client, compared_survey):
    html = client.get(f"/networks?survey_id={compared_survey}").get_data(as_text=True)

    assert "CampusNet" in html
    assert "GuestNet" in html
    assert "AA:BB:CC:00:00:01" in html
    assert "same" in html.lower()
    assert "networks.js" in html


def test_networks_page_without_surveys(client):
    response = client.get("/networks")
    assert response.status_code == 200
    assert b"survey" in response.data.lower()


def test_networks_page_explains_missing_measurements(make_survey, client):
    survey_id = make_survey()
    html = client.get(f"/networks?survey_id={survey_id}").get_data(as_text=True)
    assert "No network measurements" in html or "no measurements" in html.lower()


def test_networks_api_returns_summaries_and_comparison(app, client, compared_survey):
    payload = client.get(
        f"/api/networks?survey_id={compared_survey}"
        f"&first=bssid:{CAMPUS[1].lower()}&second=bssid:{GUEST[1].lower()}"
    ).get_json()

    assert len(payload["networks"]) == 2
    assert payload["comparison"]["available"] is True
    assert payload["comparison"]["location_overlap"] == "same"
    assert payload["networks"][0]["key"].startswith("bssid:")


def test_networks_api_for_unknown_survey_is_404(client):
    assert client.get("/api/networks?survey_id=999").status_code == 404


def test_nearby_scan_is_only_run_on_request(app, client, compared_survey, monkeypatch):
    from services import wifi_scanner

    calls = []

    def _scan(timeout=5.0):
        calls.append(timeout)
        return NetworkScanResult(
            networks=[
                NearbyNetwork(
                    ssid="LabOpen",
                    bssid="AA:BB:CC:00:00:07",
                    signal_dbm=-55.0,
                    channel=36,
                    frequency_mhz=5180,
                    security="Open",
                    source="netsh",
                )
            ],
            source="netsh wlan show networks",
        )

    monkeypatch.setattr(wifi_scanner, "get_nearby_networks", _scan)

    client.get(f"/networks?survey_id={compared_survey}")
    assert calls == []

    html = client.get(f"/networks?survey_id={compared_survey}&scan=1").get_data(as_text=True)
    assert calls and "LabOpen" in html and "AA:BB:CC:00:00:07" in html

    payload = client.get("/api/networks/nearby").get_json()
    assert payload["networks"][0]["ssid"] == "LabOpen"
    assert payload["error"] is None
    assert len(calls) == 2


def test_nearby_scan_errors_are_shown(app, client, compared_survey, monkeypatch):
    from services import wifi_scanner

    monkeypatch.setattr(
        wifi_scanner,
        "get_nearby_networks",
        lambda timeout=5.0: NetworkScanResult(
            error="netsh was not found on this computer.", error_code="tool_missing"
        ),
    )
    html = client.get(f"/networks?survey_id={compared_survey}&scan=1").get_data(as_text=True)
    assert "netsh was not found" in html
