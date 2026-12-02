"""Per-survey coverage analytics and charts."""

from __future__ import annotations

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
from services.analytics import build_analytics_payload, empty_analytics_payload
from services.coverage import list_surveys
from services.settings_store import current_score_config

analytics_bp = Blueprint("analytics", __name__)


@analytics_bp.route("/analytics")
def analytics_page():
    surveys = list_surveys()
    if not surveys:
        return render_template(
            "analytics.html", surveys=[], survey=None, payload=None
        )

    requested_id = request.args.get("survey_id", type=int)
    survey = next((item for item in surveys if item.id == requested_id), None)
    if requested_id is not None and survey is None:
        flash("That survey does not exist. Showing the most recent survey instead.", "error")
    if survey is None:
        survey = surveys[0]

    payload = build_analytics_payload(
        survey,
        current_app.config["SIGNAL_THRESHOLDS"],
        current_score_config(),
    )
    return render_template(
        "analytics.html",
        surveys=surveys,
        survey=survey,
        payload=payload,
        analytics_url=url_for("analytics.analytics_data", survey_id=survey.id),
    )


@analytics_bp.route("/api/surveys/<int:survey_id>/analytics")
def analytics_data(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404
    if not survey.measurements:
        return jsonify(empty_analytics_payload(survey))
    return jsonify(
        build_analytics_payload(
            survey,
            current_app.config["SIGNAL_THRESHOLDS"],
            current_score_config(),
        )
    )
