"""Signal history page and JSON API."""

from __future__ import annotations

from dataclasses import replace

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    render_template,
    request,
    url_for,
)

from models.database import Survey, db
from services.coverage import list_surveys
from services.history import (
    HistoryFilterError,
    HistoryFilters,
    build_period_comparison,
    filters_from_mapping,
    insufficient_history,
    location_options,
    network_options,
    parse_period,
    query_measurements,
    signal_statistics,
    time_series,
    variation_description,
)

history_bp = Blueprint("history", __name__)


def _selected_survey(surveys):
    requested_id = request.args.get("survey_id", type=int)
    survey = next((item for item in surveys if item.id == requested_id), None)
    if requested_id is not None and survey is None:
        flash("That survey does not exist. Showing the most recent survey instead.", "error")
    return survey or surveys[0]


def _period_filters(filters: HistoryFilters) -> HistoryFilters:
    """Same survey/network/location filters, but no date/time restriction."""
    return HistoryFilters(
        survey_id=filters.survey_id,
        location=filters.location,
        ssid=filters.ssid,
        bssid=filters.bssid,
    )


def _build_payload(survey: Survey, filters: HistoryFilters) -> dict:
    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    measurements = query_measurements(filters)
    stats = signal_statistics(measurements)
    series = time_series(
        measurements,
        survey,
        max_points=current_app.config["HISTORY_MAX_CHART_POINTS"],
        thresholds=thresholds,
    )
    location_series = None
    if filters.location:
        location_series = time_series(
            measurements,
            survey,
            max_points=current_app.config["HISTORY_MAX_CHART_POINTS"],
            thresholds=thresholds,
        )

    period_a = parse_period(request.args, "a")
    period_b = parse_period(request.args, "b")
    period_comparison = None
    if any(period_a) or any(period_b):
        period_comparison = build_period_comparison(
            query_measurements(_period_filters(filters)),
            period_a,
            period_b,
            max_points=current_app.config["HISTORY_MAX_CHART_POINTS"],
        )

    return {
        "measurements": measurements,
        "statistics": stats,
        "series": series,
        "location_series": location_series,
        "period_comparison": period_comparison,
        "insufficient": insufficient_history(measurements),
        "variation_text": variation_description(stats),
    }


@history_bp.route("/history")
def history_page():
    surveys = list_surveys()
    if not surveys:
        return render_template(
            "history.html", surveys=[], survey=None, filters=None, payload=None
        )

    survey = _selected_survey(surveys)
    try:
        filters = replace(filters_from_mapping(request.args), survey_id=survey.id)
        payload = _build_payload(survey, filters)
        period_error = None
    except HistoryFilterError as exc:
        flash(str(exc), "error")
        filters = HistoryFilters(survey_id=survey.id)
        payload = _build_payload(survey, filters)
        period_error = str(exc)

    return render_template(
        "history.html",
        surveys=surveys,
        survey=survey,
        filters=filters,
        payload=payload,
        location_options=location_options(
            survey, current_app.config["SIGNAL_THRESHOLDS"]
        ),
        network_options=network_options(survey.measurements),
        period_error=period_error,
        history_url=url_for("history.history_data", survey_id=survey.id),
    )


@history_bp.route("/api/history")
def history_data():
    surveys = list_surveys()
    if not surveys:
        return jsonify({"error": "No surveys exist yet."}), 404

    requested_id = request.args.get("survey_id", type=int)
    survey = db.session.get(Survey, requested_id) if requested_id is not None else surveys[0]
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404

    try:
        filters = replace(filters_from_mapping(request.args), survey_id=survey.id)
        payload = _build_payload(survey, filters)
    except HistoryFilterError as exc:
        return jsonify({"error": str(exc)}), 400

    stats = payload["statistics"]
    return jsonify(
        {
            "survey": survey.to_dict(),
            "filters": filters.as_query_args(),
            "statistics": (
                {
                    **stats,
                    "first_timestamp": stats["first_timestamp"].strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    "last_timestamp": stats["last_timestamp"].strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                }
                if stats
                else None
            ),
            "series": payload["series"],
            "location_series": payload["location_series"],
            "period_comparison": payload["period_comparison"],
            "insufficient": payload["insufficient"],
            "variation_text": payload["variation_text"],
        }
    )
