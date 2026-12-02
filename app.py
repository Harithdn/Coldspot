"""ColdSpot - Wi-Fi coverage and dead-zone mapping (Phase 2).

Start the application with::

    python app.py

then open http://127.0.0.1:5000 in a browser.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, render_template
from sqlalchemy.exc import SQLAlchemyError

from config.config import Config
from models.database import db
from routes.analytics import analytics_bp
from routes.dashboard import dashboard_bp
from routes.heatmap import heatmap_bp
from routes.history import history_bp
from routes.measurement import measurement_bp
from routes.networks import networks_bp
from routes.reports import reports_bp
from routes.settings import settings_bp
from routes.survey import survey_bp
from services.csrf import get_csrf_token, protect_against_csrf
from services.migrations import ensure_schema
from services.settings_store import load_settings
from services.signal_analyzer import CATEGORY_INFO, CATEGORY_ORDER


def _ensure_database_directory(app: Flask) -> None:
    """Create the folder that holds the SQLite file if it is missing."""
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    prefix = "sqlite:///"
    if not uri.startswith(prefix):
        return
    database_path = Path(uri[len(prefix):])
    if database_path.parent and not database_path.parent.exists():
        database_path.parent.mkdir(parents=True, exist_ok=True)


def _format_datetime(value: datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    return value.strftime(fmt) if value else "-"


def _format_dbm(value: float | None, digits: int = 1) -> str:
    return f"{value:.{digits}f} dBm" if value is not None else "-"


def _register_template_helpers(app: Flask) -> None:
    app.jinja_env.filters["datetime"] = _format_datetime
    app.jinja_env.filters["dbm"] = _format_dbm

    @app.context_processor
    def inject_signal_legend() -> dict[str, Any]:
        """Make the category colours and ranges available to every template."""
        thresholds = app.config["SIGNAL_THRESHOLDS"]
        return {
            "csrf_token": get_csrf_token,
            "category_info": {
                category.value: CATEGORY_INFO[category] for category in CATEGORY_ORDER
            },
            "legend_items": [
                {
                    "category": category.value,
                    "label": CATEGORY_INFO[category].label,
                    "color": CATEGORY_INFO[category].color,
                    "text_color": CATEGORY_INFO[category].text_color,
                    "range": thresholds.range_text(category),
                    "description": CATEGORY_INFO[category].description,
                }
                for category in CATEGORY_ORDER
            ],
        }


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(400)
    def bad_request(error: Exception):
        message = getattr(error, "description", "The request could not be processed.")
        return render_template("errors/400.html", message=message), 400

    @app.errorhandler(404)
    def page_not_found(_error: Exception):
        return render_template("errors/404.html"), 404

    @app.errorhandler(SQLAlchemyError)
    def database_error(_error: SQLAlchemyError):
        db.session.rollback()
        app.logger.exception("Unhandled database error")
        return (
            render_template(
                "errors/500.html",
                message=(
                    "A database error occurred. Check that the data folder is "
                    "writable and try again."
                ),
            ),
            500,
        )

    @app.errorhandler(500)
    def internal_server_error(_error: Exception):
        db.session.rollback()
        return (
            render_template(
                "errors/500.html",
                message="Something went wrong while handling your request.",
            ),
            500,
        )


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Build and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    _ensure_database_directory(app)
    db.init_app(app)

    # Create the SQLite database and tables on first start, then apply the
    # additive Phase 2 migrations so Phase 1 databases keep their data.
    with app.app_context():
        try:
            db.create_all()
        except SQLAlchemyError as exc:
            raise RuntimeError(
                "The database could not be prepared at "
                f"{app.config['SQLALCHEMY_DATABASE_URI']}: {exc}"
            ) from exc
    try:
        ensure_schema(app)
        load_settings(app)
    except SQLAlchemyError as exc:
        raise RuntimeError(
            f"The database schema could not be upgraded: {exc}"
        ) from exc

    upload_folder = Path(app.config["UPLOAD_FOLDER"])
    if not upload_folder.exists():
        upload_folder.mkdir(parents=True, exist_ok=True)

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(survey_bp)
    app.register_blueprint(measurement_bp)
    app.register_blueprint(heatmap_bp)
    app.register_blueprint(history_bp)
    app.register_blueprint(networks_bp)
    app.register_blueprint(analytics_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(settings_bp)

    @app.before_request
    def _check_csrf_token() -> None:
        """Reject form submissions that do not carry the session's CSRF token."""
        if app.config["CSRF_PROTECT"]:
            protect_against_csrf()

    _register_template_helpers(app)
    _register_error_handlers(app)
    return app


if __name__ == "__main__":
    application = create_app()
    application.run(
        host=os.environ.get("COLDSPOT_HOST", "127.0.0.1"),
        port=int(os.environ.get("COLDSPOT_PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
