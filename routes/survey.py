"""Survey creation, listing and deletion."""

from __future__ import annotations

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

from models.database import Survey, db
from services.coverage import list_surveys, summarize_surveys
from services.validators import validate_survey_input

survey_bp = Blueprint("survey", __name__, url_prefix="/surveys")


@survey_bp.route("/")
def list_surveys_page():
    stats = summarize_surveys(list_surveys(), current_app.config["SIGNAL_THRESHOLDS"])
    return render_template("surveys.html", stats=stats)


@survey_bp.route("/new", methods=["GET", "POST"])
def create_survey():
    max_grid_size = current_app.config["MAX_GRID_SIZE"]
    errors: dict[str, str] = {}
    form: dict[str, object] = {}

    if request.method == "POST":
        form, errors = validate_survey_input(request.form, max_grid_size)
        if errors:
            flash("Please correct the highlighted fields.", "error")
        else:
            survey = Survey(
                name=form["name"],
                building=form["building"],
                floor=form["floor"],
                grid_width=form["grid_width"],
                grid_height=form["grid_height"],
            )
            try:
                db.session.add(survey)
                db.session.commit()
            except (SQLAlchemyError, ValueError):
                db.session.rollback()
                current_app.logger.exception("Could not save the survey")
                flash(
                    "The survey could not be saved because of a database error. "
                    "Please try again.",
                    "error",
                )
            else:
                flash(
                    f"Survey '{survey.name}' created. "
                    "Select a grid cell to record your first measurement.",
                    "success",
                )
                return redirect(url_for("survey.list_surveys_page"))

    status = 400 if errors else 200
    return (
        render_template(
            "create_survey.html", form=form, errors=errors, max_grid_size=max_grid_size
        ),
        status,
    )


@survey_bp.route("/<int:survey_id>/delete", methods=["GET"])
def confirm_delete(survey_id: int):
    """Confirmation page - also the fallback when JavaScript is unavailable."""
    survey = db.get_or_404(Survey, survey_id)
    return render_template(
        "confirm_delete.html",
        survey=survey,
        measurement_count=len(survey.measurements),
    )


@survey_bp.route("/<int:survey_id>/delete", methods=["POST"])
def delete_survey(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        flash("That survey no longer exists.", "error")
        return redirect(url_for("survey.list_surveys_page"))

    name = survey.name
    try:
        db.session.delete(survey)  # measurements are removed with the survey
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not delete survey %s", survey_id)
        flash("The survey could not be deleted because of a database error.", "error")
    else:
        flash(f"Survey '{name}' and all of its measurements were deleted.", "success")
    return redirect(url_for("survey.list_surveys_page"))
