"""Manual measurement recording and the current Wi-Fi panel."""

from __future__ import annotations

from collections import Counter

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy.exc import SQLAlchemyError

from models.database import Measurement, Survey, db
from services import wifi_scanner
from services.coverage import list_surveys
from services.signal_analyzer import CATEGORY_INFO, classify_signal
from services.validators import GridCoordinateError, validate_grid_coordinate

measurement_bp = Blueprint("measurement", __name__)

RECENT_MEASUREMENT_LIMIT = 10


def _read_wifi():
    """Read the current connection and classify its signal strength."""
    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    wifi = wifi_scanner.get_wifi_info(current_app.config["WIFI_COMMAND_TIMEOUT"])
    category = (
        classify_signal(wifi.signal_dbm, thresholds) if wifi.signal_dbm is not None else None
    )
    return wifi, (CATEGORY_INFO[category] if category else None)


@measurement_bp.route("/measure", methods=["GET"])
def measure_page():
    surveys = list_surveys()
    requested_id = request.args.get("survey_id", type=int)
    survey = next((item for item in surveys if item.id == requested_id), None)
    if requested_id is not None and survey is None:
        flash("The selected survey does not exist. Choose one from the list.", "error")

    selected_x = request.args.get("x", type=int)
    selected_y = request.args.get("y", type=int)
    if survey is not None and selected_x is not None and selected_y is not None:
        try:
            selected_x, selected_y = validate_grid_coordinate(survey, selected_x, selected_y)
        except GridCoordinateError:
            selected_x = selected_y = None
    else:
        selected_x = selected_y = None

    measured_cells: Counter[tuple[int, int]] = Counter()
    recent: list[Measurement] = []
    if survey is not None:
        measured_cells = Counter((m.x, m.y) for m in survey.measurements)
        recent = survey.measurements[:RECENT_MEASUREMENT_LIMIT]

    wifi, wifi_category = _read_wifi()
    return render_template(
        "measure.html",
        surveys=surveys,
        survey=survey,
        selected_x=selected_x,
        selected_y=selected_y,
        measured_cells=measured_cells,
        recent=recent,
        wifi=wifi,
        wifi_category=wifi_category,
    )


@measurement_bp.route("/measure", methods=["POST"])
def record_measurement():
    survey_id = request.form.get("survey_id", type=int)
    survey = db.session.get(Survey, survey_id) if survey_id is not None else None
    if survey is None:
        flash("Select a survey before recording a measurement.", "error")
        return redirect(url_for("measurement.measure_page"))

    try:
        x, y = validate_grid_coordinate(survey, request.form.get("x"), request.form.get("y"))
    except GridCoordinateError as exc:
        flash(str(exc), "error")
        return redirect(url_for("measurement.measure_page", survey_id=survey.id))

    # Always read the live Wi-Fi information on the server; values shown on the
    # page are never trusted, and nothing is recorded when they are missing.
    wifi = wifi_scanner.get_wifi_info(current_app.config["WIFI_COMMAND_TIMEOUT"])
    if not wifi.can_record:
        flash(
            wifi.error or "Wi-Fi information is unavailable, so nothing was recorded.",
            "error",
        )
        return redirect(url_for("measurement.measure_page", survey_id=survey.id, x=x, y=y))

    measurement = Measurement(
        survey=survey,
        x=x,
        y=y,
        ssid=wifi.ssid,
        bssid=wifi.bssid,
        signal_dbm=wifi.signal_dbm,
        signal_percent=wifi.signal_percent,
        signal_dbm_estimated=wifi.signal_dbm_estimated,
        channel=wifi.channel,
        ip_address=wifi.ip_address,
        gateway=wifi.gateway,
    )
    try:
        db.session.add(measurement)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        current_app.logger.exception("Could not save the measurement")
        flash(
            "The measurement could not be saved because of a database error. "
            "Please try again.",
            "error",
        )
    else:
        percent = f" ({wifi.signal_percent}%)" if wifi.signal_percent is not None else ""
        flash(
            f"Recorded {wifi.signal_dbm:.0f} dBm{percent} at cell ({x}, {y}) "
            f"of '{survey.name}'.",
            "success",
        )
    return redirect(url_for("measurement.measure_page", survey_id=survey.id, x=x, y=y))


@measurement_bp.route("/wifi/panel")
def wifi_panel():
    """HTML fragment used by the "Refresh" buttons to update the Wi-Fi panel."""
    wifi, wifi_category = _read_wifi()
    return render_template("partials/wifi_panel.html", wifi=wifi, wifi_category=wifi_category)
