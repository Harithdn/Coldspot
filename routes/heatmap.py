"""Coverage heatmap page and its JSON data endpoint."""

from __future__ import annotations

import re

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
from services.coverage import analyze_survey, build_heatmap_payload, list_surveys
from services.floorplan import floorplan_exists, validate_normalized_point
from services.floorplan_map import build_floorplan_payload
from services.scoring import compute_coverage_score, score_explanation
from services.settings_store import current_score_config
from services.validators import GridCoordinateError, validate_grid_coordinate

heatmap_bp = Blueprint("heatmap", __name__)

_CELL_RE = re.compile(r"(\d+),(\d+)")


def _initial_cell(survey: Survey, raw: str | None) -> str | None:
    """Validate the optional ``?cell=x,y`` parameter used to pre-select a cell."""
    if not raw:
        return None
    match = _CELL_RE.fullmatch(raw.strip())
    if not match:
        return None
    try:
        x, y = validate_grid_coordinate(survey, match.group(1), match.group(2))
    except GridCoordinateError:
        return None
    return f"{x},{y}"


def _initial_point(raw: str | None) -> str | None:
    """Validate the optional ``?point=nx,ny`` floor-plan parameter."""
    if not raw or "," not in raw:
        return None
    x_raw, _, y_raw = raw.partition(",")
    try:
        x, y = validate_normalized_point(x_raw, y_raw)
    except ValueError:
        return None
    return f"{x:.4f},{y:.4f}"


@heatmap_bp.route("/heatmap")
def heatmap_page():
    surveys = list_surveys()
    if not surveys:
        return render_template("heatmap.html", surveys=[], survey=None, analysis=None)

    requested_id = request.args.get("survey_id", type=int)
    survey = next((item for item in surveys if item.id == requested_id), None)
    if requested_id is not None and survey is None:
        flash("That survey does not exist. Showing the most recent survey instead.", "error")
    if survey is None:
        survey = surveys[0]

    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    analysis = analyze_survey(survey, thresholds)
    score = compute_coverage_score(survey, thresholds, current_score_config())
    floorplan_available = survey.has_floorplan and floorplan_exists(
        survey, current_app.config["UPLOAD_FOLDER"]
    )
    floorplan_url = None
    if floorplan_available:
        floorplan_url = url_for(
            "survey.floorplan_file", filename=survey.floorplan_image
        )
    return render_template(
        "heatmap.html",
        surveys=surveys,
        survey=survey,
        analysis=analysis,
        score=score,
        heatmap_url=url_for("heatmap.heatmap_data", survey_id=survey.id),
        floorplan_url=floorplan_url,
        floorplan_available=floorplan_available,
        floorplan_data_url=url_for("heatmap.floorplan_data", survey_id=survey.id),
        initial_cell=_initial_cell(survey, request.args.get("cell")),
        initial_point=_initial_point(request.args.get("point")),
        target_ssid=(request.args.get("target_ssid") or "").strip() or None,
        target_bssid=(request.args.get("target_bssid") or "").strip() or None,
    )


@heatmap_bp.route("/api/surveys/<int:survey_id>/heatmap")
def heatmap_data(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404
    analysis = analyze_survey(survey, current_app.config["SIGNAL_THRESHOLDS"])
    return jsonify(build_heatmap_payload(survey, analysis))


@heatmap_bp.route("/api/surveys/<int:survey_id>/floorplan")
def floorplan_data(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404
    image_url = None
    if survey.has_floorplan and floorplan_exists(
        survey, current_app.config["UPLOAD_FOLDER"]
    ):
        image_url = url_for("survey.floorplan_file", filename=survey.floorplan_image)
    payload = build_floorplan_payload(
        survey, current_app.config["SIGNAL_THRESHOLDS"], image_url
    )
    payload["floorplan"]["has_image"] = image_url is not None
    return jsonify(payload)


@heatmap_bp.route("/api/surveys/<int:survey_id>/score")
def coverage_score(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404
    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    score = compute_coverage_score(survey, thresholds, current_score_config())
    return jsonify(
        {
            "score": score.to_dict(),
            "explanation": score_explanation(score, thresholds),
        }
    )
