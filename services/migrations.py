"""Small, safe SQLite schema migrations for ColdSpot.

``db.create_all()`` creates missing tables but never adds columns to an
existing table.  Phase 1 databases therefore need a few ``ALTER TABLE``
statements before the Phase 2 models can use them.  Every statement here is:

* additive - no column or table is ever dropped,
* idempotent - running it twice is harmless,
* backward compatible - existing rows keep their data and receive sensible
  defaults (for example ``mapping_mode = 'grid'``).

The migration runs automatically from :func:`app.create_app`.
"""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask
from sqlalchemy import Connection

from models.database import db

logger = logging.getLogger(__name__)

#: table name -> list of (column name, SQLite column definition)
COLUMN_MIGRATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "surveys": (
        ("mapping_mode", "VARCHAR(20) NOT NULL DEFAULT 'grid'"),
        ("floorplan_image", "VARCHAR(255)"),
        ("floorplan_original_name", "VARCHAR(255)"),
        ("floorplan_width_m", "FLOAT"),
        ("floorplan_height_m", "FLOAT"),
        ("router_x", "FLOAT"),
        ("router_y", "FLOAT"),
    ),
    "measurements": (
        ("norm_x", "FLOAT"),
        ("norm_y", "FLOAT"),
        ("frequency_mhz", "INTEGER"),
        ("security", "VARCHAR(64)"),
    ),
}

#: Indexes that keep the Phase 2 history/network queries fast.
INDEX_MIGRATIONS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_measurements_survey_timestamp "
    "ON measurements (survey_id, timestamp)",
    "CREATE INDEX IF NOT EXISTS ix_measurements_survey_network "
    "ON measurements (survey_id, ssid, bssid)",
    "CREATE INDEX IF NOT EXISTS ix_measurements_survey_position "
    "ON measurements (survey_id, norm_x, norm_y)",
)


def _table_columns(connection: Connection, table: str) -> set[str]:
    rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
    return {row[1] for row in rows}


def _table_exists(connection: Connection, table: str) -> bool:
    row = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def run_migrations(connection: Connection) -> list[str]:
    """Apply missing columns/indexes and return a list of changes made."""
    changes: list[str] = []
    for table, columns in COLUMN_MIGRATIONS.items():
        if not _table_exists(connection, table):
            # ``db.create_all()`` creates brand-new tables with every column.
            continue
        existing = _table_columns(connection, table)
        for name, definition in columns:
            if name in existing:
                continue
            connection.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
            )
            changes.append(f"{table}.{name}")
            logger.info("Added missing column %s.%s", table, name)

    for statement in INDEX_MIGRATIONS:
        connection.exec_driver_sql(statement)
    return changes


def ensure_schema(app: Flask) -> list[str]:
    """Run the additive migrations inside the application's app context."""
    with app.app_context():
        with db.engine.begin() as connection:
            return run_migrations(connection)


def schema_status() -> dict[str, Any]:
    """Return which Phase 2 columns exist (used by tests and diagnostics)."""
    with db.engine.connect() as connection:
        return {
            table: sorted(_table_columns(connection, table))
            for table in COLUMN_MIGRATIONS
        }
