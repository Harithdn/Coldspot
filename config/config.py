"""Application configuration for ColdSpot.

Every value can be overridden with an environment variable so the project can
be tuned without editing code (see the README for the full list).
"""

from __future__ import annotations

import os
from pathlib import Path

from services.signal_analyzer import load_thresholds_from_env

#: Project root (the directory that contains app.py).
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_DATABASE_PATH = DATA_DIR / "coldspot.db"


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number, got {raw!r}.") from exc


def _float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}.") from exc


class Config:
    """Default configuration used by :func:`app.create_app`."""

    # Flask needs a secret key for flash messages and the CSRF token.  Override
    # it with COLDSPOT_SECRET_KEY if the app is ever exposed beyond your laptop.
    SECRET_KEY = os.environ.get("COLDSPOT_SECRET_KEY", "coldspot-development-secret-key")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Require a CSRF token on every form submission (see services/csrf.py).
    CSRF_PROTECT = os.environ.get("COLDSPOT_CSRF_PROTECT", "1") != "0"

    # SQLite database.  Set COLDSPOT_DATABASE to use a different file.
    SQLALCHEMY_DATABASE_URI = (
        os.environ.get("COLDSPOT_DATABASE")
        or f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Largest grid dimension (in cells) a survey may use.
    MAX_GRID_SIZE = _int_env("COLDSPOT_MAX_GRID_SIZE", 25)

    # Signal quality thresholds (dBm) used by the whole application.
    SIGNAL_THRESHOLDS = load_thresholds_from_env()

    # How long to wait for a system Wi-Fi command such as ``netsh``.
    WIFI_COMMAND_TIMEOUT = _float_env("COLDSPOT_WIFI_TIMEOUT", 5.0)

    # How many rows the dashboard shows in its "recent" tables.
    RECENT_LIMIT = _int_env("COLDSPOT_RECENT_LIMIT", 8)
