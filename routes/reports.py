"""Survey report preview and PDF/CSV/JSON exports."""

from __future__ import annotations

import re
from datetime import datetime

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    url_for,
)

from models.database import Survey, db
from services.coverage import list_surveys
from services.heatmap_image import render_heatmap_png
from services.reports import (
    ReportError,
    build_report_context,
    measurements_csv,
    render_pdf_report,
    report_json,
)
from services.settings_store import current_score_config

reports_bp = Blueprint("reports", __name__)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")
    return cleaned or "survey"


def _get_survey_or_redirect(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        flash("That survey no longer exists.", "error")
        return None
    return survey


@reports_bp.route("/reports")
def reports_page():
    surveys = list_surveys()
    return render_template("reports.html", surveys=surveys)


@reports_bp.route("/reports/<int:survey_id>")
def report_preview(survey_id: int):
    survey = _get_survey_or_redirect(survey_id)
    if survey is None:
        return redirect(url_for("reports.reports_page"))
    context = build_report_context(
        survey,
        current_app.config["SIGNAL_THRESHOLDS"],
        current_score_config(),
        current_app.config["UPLOAD_FOLDER"],
    )
    return render_template(
        "report_preview.html",
        survey=survey,
        context=context,
        heatmap_image_url=url_for("reports.report_heatmap_image", survey_id=survey.id),
    )


@reports_bp.route("/reports/<int:survey_id>/heatmap.png")
def report_heatmap_image(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        return Response("Survey not found.", status=404, mimetype="text/plain")
    png = render_heatmap_png(
        survey,
        current_app.config["SIGNAL_THRESHOLDS"],
        current_app.config["UPLOAD_FOLDER"],
    )
    return Response(png, mimetype="image/png")


@reports_bp.route("/reports/<int:survey_id>/export.csv")
def export_csv(survey_id: int):
    survey = _get_survey_or_redirect(survey_id)
    if survey is None:
        return redirect(url_for("reports.reports_page"))
    filename = f"coldspot-{_safe_filename(survey.name)}.csv"
    return Response(
        measurements_csv(survey),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@reports_bp.route("/reports/<int:survey_id>/export.json")
def export_json(survey_id: int):
    survey = _get_survey_or_redirect(survey_id)
    if survey is None:
        return redirect(url_for("reports.reports_page"))
    payload = report_json(
        survey,
        current_app.config["SIGNAL_THRESHOLDS"],
        current_score_config(),
        generated_at=datetime.now(),
    )
    filename = f"coldspot-{_safe_filename(survey.name)}.json"
    response = jsonify(payload)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@reports_bp.route("/reports/<int:survey_id>/export.pdf")
def export_pdf(survey_id: int):
    survey = _get_survey_or_redirect(survey_id)
    if survey is None:
        return redirect(url_for("reports.reports_page"))
    try:
        context = build_report_context(
            survey,
            current_app.config["SIGNAL_THRESHOLDS"],
            current_score_config(),
            current_app.config["UPLOAD_FOLDER"],
        )
        pdf = render_pdf_report(context, current_app.config["SIGNAL_THRESHOLDS"])
    except ReportError as exc:
        flash(str(exc), "error")
        return redirect(url_for("reports.report_preview", survey_id=survey.id))

    filename = f"coldspot-{_safe_filename(survey.name)}.pdf"
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
