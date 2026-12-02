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


class Survey(db.Model):
    """One indoor area that is being mapped, for example "Computer Lab"."""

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

    @property
    def total_cells(self) -> int:
        return self.grid_width * self.grid_height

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
        }

    def __repr__(self) -> str:
        return f"<Survey {self.id} {self.name!r} {self.grid_width}x{self.grid_height}>"


class Measurement(db.Model):
    """A single Wi-Fi reading taken at one grid cell of a survey."""

    __tablename__ = "measurements"
    __table_args__ = (
        db.CheckConstraint("x >= 1 AND y >= 1", name="ck_measurements_coords_positive"),
        db.Index("ix_measurements_survey_cell", "survey_id", "x", "y"),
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

    survey = db.relationship("Survey", back_populates="measurements")

    @validates("x", "y")
    def _validate_coordinate(self, key: str, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive whole number.")
        return value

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
        }

    def __repr__(self) -> str:
        return (
            f"<Measurement {self.id} survey={self.survey_id} "
            f"({self.x}, {self.y}) {self.signal_dbm} dBm>"
        )
