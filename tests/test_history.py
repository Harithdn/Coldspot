"""Phase 2 tests: signal history filters, statistics and charts."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from models.database import Measurement, db
from services.history import (
    HistoryFilterError,
    HistoryFilters,
    build_period_comparison,
    filters_from_mapping,
    insufficient_history,
    network_options,
    query_measurements,
    signal_statistics,
    time_series,
    variation_description,
)


@pytest.fixture
def survey_id(make_survey):
    return make_survey(name="History Lab", width=4, height=3)


def seed_history(app, survey_id: int) -> None:
    """Three days of readings at two locations, oldest first."""
    base = datetime(2025, 3, 1, 9, 0, 0)
    rows = [
        (1, 1, -52.0, "CampusNet", "AA:BB:CC:00:00:01", base),
        (1, 1, -58.0, "CampusNet", "AA:BB:CC:00:00:01", base + timedelta(hours=1)),
        (2, 2, -74.0, "CampusNet", "AA:BB:CC:00:00:01", base + timedelta(days=1)),
        (2, 2, -82.0, "CampusNet", "AA:BB:CC:00:00:01", base + timedelta(days=1, hours=2)),
        (3, 3, -90.0, "GuestNet", "AA:BB:CC:00:00:02", base + timedelta(days=2)),
    ]
    with app.app_context():
        for x, y, dbm, ssid, bssid, timestamp in rows:
            db.session.add(
                Measurement(
                    survey_id=survey_id,
                    x=x,
                    y=y,
                    signal_dbm=dbm,
                    ssid=ssid,
                    bssid=bssid,
                    signal_dbm_estimated=False,
                    timestamp=timestamp,
                )
            )
        db.session.commit()


# ---------------------------------------------------------------------------
# Filter parsing
# ---------------------------------------------------------------------------


def test_filters_parse_dates_times_and_networks():
    filters = filters_from_mapping(
        {
            "survey_id": "3",
            "location": "cell:1:2",
            "ssid": "CampusNet",
            "bssid": " AA:BB:CC:00:00:01 ",
            "date_from": "2025-03-01",
            "date_to": "2025-03-02",
            "time_from": "08:30",
            "time_to": "18:00",
        }
    )
    assert filters.survey_id == 3
    assert filters.location == "cell:1:2"
    assert filters.bssid == "AA:BB:CC:00:00:01"
    assert filters.date_from.isoformat() == "2025-03-01"
    assert filters.time_to.isoformat() == "18:00:00"
    assert filters.as_query_args()["date_from"] == "2025-03-01"


@pytest.mark.parametrize(
    "mapping, message",
    [
        ({"date_from": "01-03-2025"}, "YYYY-MM-DD"),
        ({"time_from": "25:00"}, "HH:MM"),
        ({"date_from": "2025-03-05", "date_to": "2025-03-01"}, "on or before"),
        ({"time_from": "18:00", "time_to": "09:00"}, "on or before"),
        ({"survey_id": "abc"}, "whole number"),
    ],
)
def test_invalid_filters_raise_a_clear_error(mapping, message):
    with pytest.raises(HistoryFilterError, match=message):
        filters_from_mapping(mapping)


def test_blank_filters_are_treated_as_unset():
    filters = filters_from_mapping({"ssid": "  ", "date_from": ""})
    assert filters.ssid is None and filters.date_from is None


# ---------------------------------------------------------------------------
# Querying and statistics
# ---------------------------------------------------------------------------


def test_history_returns_measurements_oldest_first(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters(survey_id=survey_id))
        assert [row.signal_dbm for row in rows] == [-52.0, -58.0, -74.0, -82.0, -90.0]


def test_history_can_be_filtered_by_survey_location_network_and_time(app, survey_id):
    seed_history(app, survey_id)
    other = None
    with app.app_context():
        rows = query_measurements(
            HistoryFilters(survey_id=survey_id, location="cell:2:2")
        )
        assert len(rows) == 2

        rows = query_measurements(HistoryFilters(survey_id=survey_id, ssid="GuestNet"))
        assert [row.signal_dbm for row in rows] == [-90.0]

        rows = query_measurements(
            HistoryFilters(survey_id=survey_id, bssid="AA:BB:CC:00:00:01")
        )
        assert len(rows) == 4

        rows = query_measurements(
            HistoryFilters(
                survey_id=survey_id,
                date_from=datetime(2025, 3, 2).date(),
                date_to=datetime(2025, 3, 2).date(),
            )
        )
        assert [row.signal_dbm for row in rows] == [-74.0, -82.0]

        rows = query_measurements(
            HistoryFilters(
                survey_id=survey_id, time_from=datetime(2025, 1, 1, 20, 0).time()
            )
        )
        # Without a date, only measurements recorded at or after 20:00 match.
        assert [row.signal_dbm for row in rows] == []
        other = survey_id
    assert other is not None


def test_history_filtering_is_scoped_to_the_survey(app, make_survey):
    first = make_survey(name="First")
    second = make_survey(name="Second")
    with app.app_context():
        db.session.add(Measurement(survey_id=first, x=1, y=1, signal_dbm=-40.0))
        db.session.add(Measurement(survey_id=second, x=1, y=1, signal_dbm=-90.0))
        db.session.commit()

        assert len(query_measurements(HistoryFilters(survey_id=first))) == 1
        assert len(query_measurements(HistoryFilters())) == 2
        assert query_measurements(HistoryFilters(survey_id=999)) == []


def test_invalid_location_filter_is_rejected():
    with pytest.raises(HistoryFilterError, match="location"):
        query_measurements(HistoryFilters(survey_id=1, location="nonsense"))


def test_signal_statistics_summarise_min_max_average_and_variation(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters(survey_id=survey_id))

    stats = signal_statistics(rows)
    assert stats["count"] == 5
    assert stats["min_dbm"] == -90.0
    assert stats["max_dbm"] == -52.0
    assert stats["avg_dbm"] == pytest.approx(-71.2)
    assert stats["variation_dbm"] > 10
    assert stats["range_dbm"] == pytest.approx(38.0)
    assert stats["first_timestamp"] < stats["last_timestamp"]


def test_signal_statistics_of_no_measurements_is_none():
    assert signal_statistics([]) is None


def test_single_measurement_has_zero_variation(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters(survey_id=survey_id, ssid="GuestNet"))
    stats = signal_statistics(rows)
    assert stats["count"] == 1
    assert stats["variation_dbm"] == 0.0
    assert "cannot be calculated" in variation_description(stats)


def test_time_series_uses_real_timestamps_and_db_values(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters(survey_id=survey_id))

    series = time_series(rows, max_points=100)
    assert series["labels"][0] == "2025-03-01 09:00:00"
    assert series["labels"][-1] == "2025-03-03 09:00:00"
    assert series["values"] == [-52.0, -58.0, -74.0, -82.0, -90.0]
    assert series["categories"][0] == "good"
    assert series["categories"][-1] == "dead_zone"
    assert series["total"] == series["shown"] == 5


def test_time_series_down_samples_but_keeps_real_endpoints(app, survey_id):
    with app.app_context():
        for index in range(300):
            db.session.add(
                Measurement(
                    survey_id=survey_id,
                    x=1,
                    y=1,
                    signal_dbm=-40.0 - (index % 50),
                    timestamp=datetime(2025, 4, 1) + timedelta(minutes=index),
                )
            )
        db.session.commit()
        rows = query_measurements(HistoryFilters(survey_id=survey_id))

    series = time_series(rows, max_points=50)
    assert series["total"] == 300
    assert series["shown"] <= 50
    assert series["labels"][0] == "2025-04-01 00:00:00"
    assert series["labels"][-1] == "2025-04-01 04:59:00"
    assert len(series["values"]) == len(series["labels"])


def test_insufficient_history_needs_two_readings():
    assert insufficient_history([]) is True
    assert insufficient_history([object()]) is True
    assert insufficient_history([object(), object()]) is False


def test_network_options_list_distinct_ssids_and_bssids(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters())
        assert network_options(rows) == {
            "ssids": ["CampusNet", "GuestNet"],
            "bssids": ["AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"],
        }


def test_period_comparison_uses_only_measurements_in_each_period(app, survey_id):
    seed_history(app, survey_id)
    with app.app_context():
        rows = query_measurements(HistoryFilters(survey_id=survey_id))

    comparison = build_period_comparison(
        rows,
        (datetime(2025, 3, 1), datetime(2025, 3, 1, 23, 59)),
        (datetime(2025, 3, 3), datetime(2025, 3, 3, 23, 59)),
    )
    first, second = comparison["periods"]
    assert first["statistics"]["count"] == 2
    assert first["statistics"]["avg_dbm"] == pytest.approx(-55.0)
    assert second["statistics"]["count"] == 1
    assert second["points"][0]["timestamp"] == "2025-03-03 09:00:00"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def test_history_page_shows_empty_state_without_measurements(make_survey, client):
    survey_id = make_survey()
    html = client.get(f"/history?survey_id={survey_id}").get_data(as_text=True)

    assert "Signal history" in html
    assert "Not enough historical data" in html


def test_history_page_without_surveys_explains_what_to_do(client):
    response = client.get("/history")
    assert response.status_code == 200
    assert b"Nothing to analyse yet" in response.data or b"survey" in response.data.lower()


def test_history_page_renders_statistics_for_seeded_data(app, client, survey_id):
    seed_history(app, survey_id)
    html = client.get(f"/history?survey_id={survey_id}").get_data(as_text=True)

    assert "-90.0 dBm" in html
    assert "-52.0 dBm" in html
    assert "-71.2 dBm" in html
    assert "2025-03-01" in html
    assert "history.js" in html
    assert "chart.umd.js" in html


def test_history_page_reports_invalid_filters(app, client, survey_id):
    seed_history(app, survey_id)
    response = client.get(f"/history?survey_id={survey_id}&date_from=oops")

    assert response.status_code == 200
    assert b"YYYY-MM-DD" in response.data


def test_history_api_returns_series_and_statistics(app, client, survey_id):
    seed_history(app, survey_id)
    payload = client.get(f"/api/history?survey_id={survey_id}&ssid=CampusNet").get_json()

    assert payload["survey"]["id"] == survey_id
    assert payload["statistics"]["count"] == 4
    assert payload["series"]["values"] == [-52.0, -58.0, -74.0, -82.0]
    assert payload["filters"]["ssid"] == "CampusNet"
    assert payload["insufficient"] is False


def test_history_api_rejects_bad_filters(app, client, survey_id):
    response = client.get(f"/api/history?survey_id={survey_id}&time_from=99:99")
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_history_api_for_unknown_survey_is_404(app, client, make_survey):
    make_survey()
    assert client.get("/api/history?survey_id=9999").status_code == 404
