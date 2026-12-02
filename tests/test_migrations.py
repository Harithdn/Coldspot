"""Phase 2 tests: additive migrations and Phase 1 backward compatibility."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app import create_app
from models.database import Measurement, Survey, db
from services.migrations import ensure_schema, run_migrations, schema_status

PHASE1_SCHEMA = """
CREATE TABLE surveys (
    id INTEGER NOT NULL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    building VARCHAR(100) NOT NULL,
    floor INTEGER NOT NULL,
    grid_width INTEGER NOT NULL,
    grid_height INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    CONSTRAINT ck_surveys_grid_positive CHECK (grid_width >= 1 AND grid_height >= 1)
);
CREATE TABLE measurements (
    id INTEGER NOT NULL PRIMARY KEY,
    survey_id INTEGER NOT NULL,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    ssid VARCHAR(64),
    bssid VARCHAR(17),
    signal_dbm FLOAT NOT NULL,
    signal_percent INTEGER,
    signal_dbm_estimated BOOLEAN NOT NULL,
    channel INTEGER,
    ip_address VARCHAR(45),
    gateway VARCHAR(45),
    timestamp DATETIME NOT NULL,
    CONSTRAINT ck_measurements_coords_positive CHECK (x >= 1 AND y >= 1),
    FOREIGN KEY(survey_id) REFERENCES surveys (id) ON DELETE CASCADE
);
CREATE INDEX ix_measurements_survey_id ON measurements (survey_id);
CREATE INDEX ix_measurements_survey_cell ON measurements (survey_id, x, y);
INSERT INTO surveys VALUES (
    1, 'Phase 1 Lab', 'Engineering Block', 2, 5, 5, '2025-01-15 09:00:00'
);
INSERT INTO measurements VALUES (
    1, 1, 2, 3, 'OldNet', '00:11:22:33:44:55', -70.0, 60, 1, 149,
    '10.0.0.5', '10.0.0.1', '2025-01-15 09:05:00'
);
INSERT INTO measurements VALUES (
    2, 1, 4, 4, 'OldNet', '00:11:22:33:44:55', -92.0, 20, 1, 149,
    '10.0.0.5', '10.0.0.1', '2025-01-15 09:10:00'
);
"""


@pytest.fixture
def phase1_database(tmp_path) -> Path:
    path = tmp_path / "phase1.db"
    connection = sqlite3.connect(path)
    connection.executescript(PHASE1_SCHEMA)
    connection.commit()
    connection.close()
    return path


def phase1_app(database: Path, tmp_path) -> Path:
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database.as_posix()}",
            "UPLOAD_FOLDER": tmp_path / "uploads",
            "CSRF_PROTECT": False,
            "WIFI_COMMAND_TIMEOUT": 0.1,
        }
    )
    return app


def columns(database: Path, table: str) -> set[str]:
    connection = sqlite3.connect(database)
    try:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    finally:
        connection.close()


def test_startup_upgrades_a_phase1_database_without_losing_data(
    phase1_database, tmp_path
):
    app = phase1_app(phase1_database, tmp_path)

    with app.app_context():
        survey = db.session.get(Survey, 1)
        assert survey.name == "Phase 1 Lab"
        assert survey.mapping_mode == "grid"
        assert survey.has_floorplan is False
        assert survey.has_router is False

        measurements = db.session.scalars(
            db.select(Measurement).order_by(Measurement.id)
        ).all()
        assert [m.signal_dbm for m in measurements] == [-70.0, -92.0]
        assert all(m.norm_x is None for m in measurements)
        assert measurements[0].ssid == "OldNet"
        assert measurements[0].ip_address == "10.0.0.5"

    assert {"mapping_mode", "router_x", "floorplan_image"} <= columns(
        phase1_database, "surveys"
    )
    assert {"norm_x", "norm_y", "frequency_mhz", "security"} <= columns(
        phase1_database, "measurements"
    )


def test_phase1_pages_still_work_after_the_migration(phase1_database, tmp_path):
    app = phase1_app(phase1_database, tmp_path)
    client = app.test_client()

    for url in ("/", "/surveys/", "/heatmap", "/measure", "/history", "/analytics",
                "/networks", "/reports"):
        assert client.get(url).status_code == 200, url

    payload = client.get("/api/surveys/1/heatmap").get_json()
    assert payload["summary"]["measured_cells"] == 2
    categories = {
        cell["category"] for cell in payload["cells"] if cell["category"] is not None
    }
    assert categories == {"fair", "dead_zone"}

    score = client.get("/api/surveys/1/score").get_json()["score"]
    assert score["measurement_count"] == 2
    assert score["available"] is False  # too few measurements for a score


def test_migration_is_idempotent(phase1_database, tmp_path):
    app = phase1_app(phase1_database, tmp_path)
    with app.app_context():
        first = ensure_schema(app)
        second = ensure_schema(app)
        assert first == []
        assert second == []
        status = schema_status()
        assert "norm_x" in status["measurements"]


def test_migration_adds_missing_indexes(phase1_database, tmp_path):
    phase1_app(phase1_database, tmp_path)
    connection = sqlite3.connect(phase1_database)
    try:
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
    finally:
        connection.close()

    assert {
        "ix_measurements_survey_timestamp",
        "ix_measurements_survey_network",
        "ix_measurements_survey_position",
    } <= names


def test_phase1_data_can_be_measured_on_again(phase1_database, tmp_path, monkeypatch):
    from services import wifi_scanner
    from tests.conftest import connected_wifi_info

    monkeypatch.setattr(wifi_scanner, "get_wifi_info", lambda *a, **k: connected_wifi_info())
    app = phase1_app(phase1_database, tmp_path)
    client = app.test_client()

    response = client.post(
        "/measure",
        data={"survey_id": "1", "x": "1", "y": "1"},
        follow_redirects=True,
    )
    assert b"Recorded" in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Measurement)) == 3


def test_migration_helper_skips_missing_tables(app):
    """``run_migrations`` must skip tables that do not exist yet."""
    with app.app_context():
        with db.engine.connect() as connection:
            assert run_migrations(connection) == []


def test_old_measurements_stay_visible_in_history(phase1_database, tmp_path):
    app = phase1_app(phase1_database, tmp_path)
    payload = app.test_client().get("/api/history?survey_id=1").get_json()

    assert payload["statistics"]["count"] == 2
    assert payload["statistics"]["min_dbm"] == -92.0
    assert payload["series"]["labels"][0] == "2025-01-15 09:05:00"


def test_exports_work_for_a_migrated_phase1_survey(phase1_database, tmp_path):
    app = phase1_app(phase1_database, tmp_path)
    client = app.test_client()

    assert client.get("/reports/1/export.csv").status_code == 200
    assert client.get("/reports/1/export.json").status_code == 200
    assert client.get("/reports/1/export.pdf").data.startswith(b"%PDF")
