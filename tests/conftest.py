"""Shared pytest fixtures for the ColdSpot test suite."""

from __future__ import annotations

import pytest

from app import create_app
from models.database import Measurement, Survey, db
from services import wifi_scanner
from services.wifi_scanner import WifiInfo


@pytest.fixture
def app(tmp_path):
    """A Flask app backed by a throw-away SQLite file."""
    database = tmp_path / "test_coldspot.db"
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database.as_posix()}",
            "UPLOAD_FOLDER": tmp_path / "uploads",
            "WIFI_COMMAND_TIMEOUT": 1.0,
            # CSRF is covered by its own tests; the other tests post directly.
            "CSRF_PROTECT": False,
        }
    )
    yield application


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def make_survey(app):
    """Create a survey directly in the database and return its id."""

    def _make(
        name: str = "Computer Lab",
        building: str = "Engineering Block",
        floor: int = 2,
        width: int = 5,
        height: int = 5,
        **overrides,
    ) -> int:
        with app.app_context():
            survey = Survey(
                name=name,
                building=building,
                floor=floor,
                grid_width=width,
                grid_height=height,
                **overrides,
            )
            db.session.add(survey)
            db.session.commit()
            return survey.id

    return _make


@pytest.fixture
def add_measurement(app):
    """Store a measurement directly in the database and return its id."""

    def _add(survey_id: int, x: int, y: int, signal_dbm: float, **overrides) -> int:
        values = {
            "ssid": "CampusNet",
            "bssid": "00:11:22:33:44:55",
            "signal_percent": 72,
            "signal_dbm_estimated": True,
            "channel": 149,
            "ip_address": "192.168.1.25",
            "gateway": "192.168.1.1",
        }
        values.update(overrides)
        with app.app_context():
            measurement = Measurement(
                survey_id=survey_id, x=x, y=y, signal_dbm=signal_dbm, **values
            )
            db.session.add(measurement)
            db.session.commit()
            return measurement.id

    return _add


@pytest.fixture
def measurement_count(app):
    def _count() -> int:
        with app.app_context():
            return db.session.scalar(db.select(db.func.count()).select_from(Measurement))

    return _count


@pytest.fixture
def survey_count(app):
    def _count() -> int:
        with app.app_context():
            return db.session.scalar(db.select(db.func.count()).select_from(Survey))

    return _count


@pytest.fixture
def fake_wifi(monkeypatch):
    """Replace the live Wi-Fi reader with a reading the test can control.

    Usage::

        fake_wifi["info"] = WifiInfo(...)   # what the next read returns
    """
    state = {"info": connected_wifi_info()}

    def _read(*_args, **_kwargs) -> WifiInfo:
        return state["info"]

    monkeypatch.setattr(wifi_scanner, "get_wifi_info", _read)
    return state


def make_image_bytes(image_format: str = "PNG", size=(400, 300), color=(200, 210, 220)) -> bytes:
    """Return a genuine in-memory image for upload tests."""
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=image_format)
    return buffer.getvalue()


def connected_wifi_info(**overrides) -> WifiInfo:
    """A realistic, fully populated reading."""
    values = {
        "available": True,
        "connected": True,
        "platform_name": "Windows",
        "source": "netsh wlan show interfaces",
        "ssid": "CampusNet",
        "bssid": "00:11:22:33:44:55",
        "signal_percent": 72,
        "signal_dbm": -64.0,
        "signal_dbm_estimated": True,
        "channel": 149,
        "radio_type": "802.11ac",
        "ip_address": "192.168.1.25",
        "gateway": "192.168.1.1",
    }
    values.update(overrides)
    return WifiInfo(**values)
