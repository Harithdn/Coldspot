"""SQLite database models for ColdSpot.

The database file and its tables are created automatically when the
application starts (see :func:`app.create_app`).

Grid coordinates are 1-based: ``x`` is the column and ``y`` is the row, so a
5 x 5 grid contains cells (1, 1) to (5, 5).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Engine, event
from sqlalchemy.orm import validates

db = SQLAlchemy()


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    """SQLite ignores foreign keys unless they are switched on per connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


#: Mapping modes a survey can use.  Grid mode is the Phase 1 behaviour.
MAPPING_MODES = ("grid", "floorplan")
DEFAULT_MAPPING_MODE = "grid"


def _validate_unit_coordinate(key: str, value: Any) -> float | None:
    """Accept ``None`` or a finite number in the inclusive range 0..1."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a number between 0 and 1.")
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{key} must be between 0 and 1.")
    return value


class Survey(db.Model):
    """One indoor area that is being mapped, for example "Computer Lab".

    A survey can use the original grid mapping or an uploaded floor plan.
    Both modes share the same ``grid_width``/``grid_height`` reference grid so
    Phase 1 measurements and analytics keep working when a floor plan is
    added later.
    """

    __tablename__ = "surveys"
    __table_args__ = (
        db.CheckConstraint(
            "grid_width >= 1 AND grid_height >= 1", name="ck_surveys_grid_positive"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    building = db.Column(db.String(100), nullable=False)
    floor = db.Column(db.Integer, nullable=False)
    grid_width = db.Column(db.Integer, nullable=False)
    grid_height = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)

    # -- Phase 2: floor-plan mapping -------------------------------------
    mapping_mode = db.Column(
        db.String(20), nullable=False, default=DEFAULT_MAPPING_MODE
    )
    floorplan_image = db.Column(db.String(255), nullable=True)
    floorplan_original_name = db.Column(db.String(255), nullable=True)
    floorplan_width_m = db.Column(db.Float, nullable=True)
    floorplan_height_m = db.Column(db.Float, nullable=True)
    router_x = db.Column(db.Float, nullable=True)
    router_y = db.Column(db.Float, nullable=True)

    # Deleting a survey deletes its measurements as well.
    measurements = db.relationship(
        "Measurement",
        back_populates="survey",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="desc(Measurement.timestamp)",
    )

    @validates("grid_width", "grid_height")
    def _validate_grid_size(self, key: str, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive whole number.")
        return value

    @validates("mapping_mode")
    def _validate_mapping_mode(self, _key: str, value: Any) -> str:
        value = str(value or DEFAULT_MAPPING_MODE)
        if value not in MAPPING_MODES:
            raise ValueError("Mapping mode must be 'grid' or 'floorplan'.")
        return value

    @validates("floorplan_width_m", "floorplan_height_m")
    def _validate_dimension(self, key: str, value: Any) -> float | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number.")
        value = float(value)
        if not 0.1 <= value <= 10_000:
            raise ValueError(f"{key} must be between 0.1 and 10000 metres.")
        return value

    @validates("router_x", "router_y")
    def _validate_router(self, key: str, value: Any) -> float | None:
        return _validate_unit_coordinate(key, value)

    @property
    def total_cells(self) -> int:
        return self.grid_width * self.grid_height

    @property
    def has_floorplan(self) -> bool:
        return bool(self.floorplan_image)

    @property
    def has_router(self) -> bool:
        return self.router_x is not None and self.router_y is not None

    @property
    def floor_label(self) -> str:
        if self.floor == 0:
            return "Ground floor"
        if self.floor < 0:
            return f"Basement {abs(self.floor)}"
        return f"Floor {self.floor}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "building": self.building,
            "floor": self.floor,
            "grid_width": self.grid_width,
            "grid_height": self.grid_height,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "mapping_mode": self.mapping_mode,
            "floorplan_image": self.floorplan_image,
            "floorplan_original_name": self.floorplan_original_name,
            "floorplan_width_m": self.floorplan_width_m,
            "floorplan_height_m": self.floorplan_height_m,
            "router_x": self.router_x,
            "router_y": self.router_y,
            "has_floorplan": self.has_floorplan,
        }

    def __repr__(self) -> str:
        return f"<Survey {self.id} {self.name!r} {self.grid_width}x{self.grid_height}>"


class Measurement(db.Model):
    """A single Wi-Fi reading taken at one grid cell of a survey."""

    __tablename__ = "measurements"
    __table_args__ = (
        db.CheckConstraint("x >= 1 AND y >= 1", name="ck_measurements_coords_positive"),
        db.Index("ix_measurements_survey_cell", "survey_id", "x", "y"),
        db.Index("ix_measurements_survey_timestamp", "survey_id", "timestamp"),
        db.Index("ix_measurements_survey_network", "survey_id", "ssid", "bssid"),
        db.Index("ix_measurements_survey_position", "survey_id", "norm_x", "norm_y"),
    )

    id = db.Column(db.Integer, primary_key=True)
    survey_id = db.Column(
        db.Integer,
        db.ForeignKey("surveys.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    x = db.Column(db.Integer, nullable=False)
    y = db.Column(db.Integer, nullable=False)
    ssid = db.Column(db.String(64), nullable=True)
    bssid = db.Column(db.String(17), nullable=True)
    signal_dbm = db.Column(db.Float, nullable=False)
    signal_percent = db.Column(db.Integer, nullable=True)
    # True when signal_dbm was estimated from a percentage rather than measured.
    signal_dbm_estimated = db.Column(db.Boolean, nullable=False, default=True)
    channel = db.Column(db.Integer, nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    gateway = db.Column(db.String(45), nullable=True)
    timestamp = db.Column(db.DateTime, nullable=False, default=datetime.now)

    # -- Phase 2 ----------------------------------------------------------
    # Position on an uploaded floor plan, normalized to 0..1 so it remains
    # valid when the image is resized.  ``x``/``y`` always contain the
    # corresponding reference-grid cell (see services/floorplan.py).
    norm_x = db.Column(db.Float, nullable=True)
    norm_y = db.Column(db.Float, nullable=True)
    frequency_mhz = db.Column(db.Integer, nullable=True)
    security = db.Column(db.String(64), nullable=True)

    survey = db.relationship("Survey", back_populates="measurements")

    @validates("x", "y")
    def _validate_coordinate(self, key: str, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive whole number.")
        return value

    @validates("norm_x", "norm_y")
    def _validate_normalized(self, key: str, value: Any) -> float | None:
        return _validate_unit_coordinate(key, value)

    @property
    def has_normalized_position(self) -> bool:
        return self.norm_x is not None and self.norm_y is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "survey_id": self.survey_id,
            "x": self.x,
            "y": self.y,
            "ssid": self.ssid,
            "bssid": self.bssid,
            "signal_dbm": self.signal_dbm,
            "signal_percent": self.signal_percent,
            "signal_dbm_estimated": self.signal_dbm_estimated,
            "channel": self.channel,
            "ip_address": self.ip_address,
            "gateway": self.gateway,
            "timestamp": self.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "norm_x": self.norm_x,
            "norm_y": self.norm_y,
            "frequency_mhz": self.frequency_mhz,
            "security": self.security,
        }

    def __repr__(self) -> str:
        return (
            f"<Measurement {self.id} survey={self.survey_id} "
            f"({self.x}, {self.y}) {self.signal_dbm} dBm>"
        )


class Setting(db.Model):
    """A small key/value store for application settings (Phase 2).

    Only non-sensitive preferences such as signal thresholds and coverage
    score weights live here.  Values are JSON encoded.
    """

    __tablename__ = "settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="{}")
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.now, onupdate=datetime.now
    )

    def __repr__(self) -> str:
        return f"<Setting {self.key!r}>"
