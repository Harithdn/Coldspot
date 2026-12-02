"""Survey creation, editing, floor plans and deletion."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from sqlalchemy.exc import SQLAlchemyError

from models.database import Survey, db
from services.coverage import list_surveys, summarize_surveys
from services.floorplan import (
    FloorplanError,
    delete_floorplan_image,
    discard_floorplan_image,
    floorplan_file_path,
    save_floorplan_image,
    validate_normalized_point,
)
from services.validators import validate_survey_input

survey_bp = Blueprint("survey", __name__, url_prefix="/surveys")


def _upload_folder():
    return current_app.config["UPLOAD_FOLDER"]


def _save_floorplan(upload, survey: Survey) -> bool:
    """Validate and store an uploaded floor plan on ``survey``.

    Returns True on success.  On failure a flash message is set and the
    survey is left untouched.
    """
    try:
        image = save_floorplan_image(
            upload,
            _upload_folder(),
            current_app.config["MAX_FLOORPLAN_BYTES"],
            current_app.config["MAX_FLOORPLAN_DIMENSION"],
        )
    except FloorplanError as exc:
        flash(str(exc), "error")
        return False

    old_image = survey.floorplan_image
    survey.floorplan_image = image.filename
    survey.floorplan_original_name = image.original_name
    survey.mapping_mode = "floorplan"
    if old_image and old_image != image.filename:
        delete_floorplan_image(old_image, _upload_folder())
    return True


def _floorplan_dimensions_from_form(form) -> tuple[float | None, float | None, dict[str, str]]:
    from services.validators import parse_float

    errors: dict[str, str] = {}
    values: list[float | None] = []
    for field, label in (
        ("floorplan_width_m", "Floor-plan width"),
        ("floorplan_height_m", "Floor-plan height"),
    ):
        raw = str(form.get(field, "") or "").strip()
        if not raw:
            values.append(None)
            continue
        try:
            values.append(parse_float(raw, label, minimum=0.1, maximum=10_000))
        except ValueError as exc:
            errors[field] = str(exc)
            values.append(None)
    return values[0], values[1], errors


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
        upload = request.files.get("floorplan_image")
        if upload and upload.filename and form.get("mapping_mode") != "floorplan":
            errors["floorplan_image"] = (
                "Choose floor-plan-based mapping to attach a floor-plan image."
            )
        if errors:
            flash("Please correct the highlighted fields.", "error")
        else:
            survey = Survey(
                name=form["name"],
                building=form["building"],
                floor=form["floor"],
                grid_width=form["grid_width"],
                grid_height=form["grid_height"],
                mapping_mode=form.get("mapping_mode", "grid"),
                floorplan_width_m=form.get("floorplan_width_m"),
                floorplan_height_m=form.get("floorplan_height_m"),
            )
            saved_image = None
            if upload and upload.filename:
                try:
                    saved_image = save_floorplan_image(
                        upload,
                        _upload_folder(),
                        current_app.config["MAX_FLOORPLAN_BYTES"],
                        current_app.config["MAX_FLOORPLAN_DIMENSION"],
                    )
                except FloorplanError as exc:
                    errors["floorplan_image"] = str(exc)
                    flash(str(exc), "error")
                else:
                    survey.floorplan_image = saved_image.filename
                    survey.floorplan_original_name = saved_image.original_name

            if not errors:
                try:
                    db.session.add(survey)
                    db.session.commit()
                except (SQLAlchemyError, ValueError):
                    db.session.rollback()
                    if saved_image is not None:
                        delete_floorplan_image(saved_image.filename, _upload_folder())
                    current_app.logger.exception("Could not save the survey")
                    flash(
                        "The survey could not be saved because of a database error. "
                        "Please try again.",
                        "error",
                    )
                else:
                    if survey.mapping_mode == "floorplan" and not survey.has_floorplan:
                        flash(
                            f"Survey '{survey.name}' created. Upload a floor plan "
                            "to start placing measurement points.",
                            "success",
                        )
                        return redirect(
                            url_for("survey.edit_survey", survey_id=survey.id)
                        )
                    flash(
                        f"Survey '{survey.name}' created. "
                        "Select a location to record your first measurement.",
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


@survey_bp.route("/<int:survey_id>/edit", methods=["GET", "POST"])
def edit_survey(survey_id: int):
    survey = db.get_or_404(Survey, survey_id)
    max_grid_size = current_app.config["MAX_GRID_SIZE"]
    errors: dict[str, str] = {}

    if request.method == "POST":
        form, errors = validate_survey_input(request.form, max_grid_size)
        if not errors:
            # Validate a new image before touching the database record, so a
            # rejected upload can never remove or replace the current plan.
            upload = request.files.get("floorplan_image")
            uploaded_image = None
            mapping_mode = form.get("mapping_mode", "grid")
            if upload and upload.filename:
                if mapping_mode != "floorplan":
                    errors["floorplan_image"] = (
                        "Choose floor-plan-based mapping to attach a floor-plan image."
                    )
                else:
                    try:
                        uploaded_image = save_floorplan_image(
                            upload,
                            _upload_folder(),
                            current_app.config["MAX_FLOORPLAN_BYTES"],
                            current_app.config["MAX_FLOORPLAN_DIMENSION"],
                        )
                    except FloorplanError as exc:
                        errors["floorplan_image"] = str(exc)

            if not errors:
                previous_image = survey.floorplan_image
                survey.name = form["name"]
                survey.building = form["building"]
                survey.floor = form["floor"]
                survey.grid_width = form["grid_width"]
                survey.grid_height = form["grid_height"]
                survey.mapping_mode = mapping_mode
                survey.floorplan_width_m = form.get("floorplan_width_m")
                survey.floorplan_height_m = form.get("floorplan_height_m")
                if uploaded_image is not None:
                    survey.floorplan_image = uploaded_image.filename
                    survey.floorplan_original_name = uploaded_image.original_name
                try:
                    db.session.commit()
                except (SQLAlchemyError, ValueError):
                    db.session.rollback()
                    if uploaded_image is not None:
                        discard_floorplan_image(uploaded_image.filename, _upload_folder())
                    current_app.logger.exception("Could not update the survey")
                    flash("The survey could not be updated. Please try again.", "error")
                else:
                    if (
                        uploaded_image is not None
                        and previous_image
                        and previous_image != uploaded_image.filename
                    ):
                        delete_floorplan_image(previous_image, _upload_folder())
                    flash(f"Survey '{survey.name}' was updated.", "success")
                    return redirect(url_for("survey.list_surveys_page"))
            else:
                # The rest of the form was invalid: drop the new image and
                # keep the survey exactly as it was.
                if uploaded_image is not None:
                    discard_floorplan_image(uploaded_image.filename, _upload_folder())
                db.session.rollback()
    else:
        form = {
            "name": survey.name,
            "building": survey.building,
            "floor": str(survey.floor),
            "grid_width": str(survey.grid_width),
            "grid_height": str(survey.grid_height),
            "mapping_mode": survey.mapping_mode,
            "floorplan_width_m": (
                "" if survey.floorplan_width_m is None else str(survey.floorplan_width_m)
            ),
            "floorplan_height_m": (
                "" if survey.floorplan_height_m is None else str(survey.floorplan_height_m)
            ),
        }

    status = 400 if errors else 200
    return (
        render_template(
            "edit_survey.html",
            survey=survey,
            form=form,
            errors=errors,
            max_grid_size=max_grid_size,
        ),
        status,
    )


@survey_bp.route("/<int:survey_id>/floorplan", methods=["POST"])
def upload_floorplan(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        flash("That survey no longer exists.", "error")
        return redirect(url_for("survey.list_surveys_page"))

    width_m, height_m, errors = _floorplan_dimensions_from_form(request.form)
    if errors:
        for message in errors.values():
            flash(message, "error")
        return redirect(url_for("survey.edit_survey", survey_id=survey.id))

    upload = request.files.get("floorplan_image")
    if not upload or not upload.filename:
        flash("Choose a PNG, JPG or JPEG image to upload.", "error")
        return redirect(url_for("survey.edit_survey", survey_id=survey.id))

    if not _save_floorplan(upload, survey):
        return redirect(url_for("survey.edit_survey", survey_id=survey.id))

    survey.floorplan_width_m = width_m
    survey.floorplan_height_m = height_m
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not save the floor plan")
        flash("The floor plan could not be saved because of a database error.", "error")
    else:
        flash(
            "Floor plan uploaded. Click the map to place measurement points and "
            "use 'Place router' to mark the access point.",
            "success",
        )
    return redirect(url_for("heatmap.heatmap_page", survey_id=survey.id))


@survey_bp.route("/<int:survey_id>/floorplan/delete", methods=["POST"])
def delete_floorplan(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        flash("That survey no longer exists.", "error")
        return redirect(url_for("survey.list_surveys_page"))

    delete_floorplan_image(survey.floorplan_image, _upload_folder())
    survey.floorplan_image = None
    survey.floorplan_original_name = None
    survey.router_x = None
    survey.router_y = None
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("The floor plan could not be removed.", "error")
    else:
        flash(
            "Floor-plan image removed. Measurements keep their normalized "
            "coordinates and can be used again if you upload a new image.",
            "success",
        )
    return redirect(url_for("survey.edit_survey", survey_id=survey.id))


@survey_bp.route("/<int:survey_id>/router", methods=["POST"])
def set_router(survey_id: int):
    survey = db.session.get(Survey, survey_id)
    if survey is None:
        if request.is_json:
            return jsonify({"error": "Survey not found."}), 404
        flash("That survey no longer exists.", "error")
        return redirect(url_for("survey.list_surveys_page"))

    payload = request.get_json(silent=True) if request.is_json else request.form
    if payload.get("clear"):
        survey.router_x = None
        survey.router_y = None
    else:
        try:
            survey.router_x, survey.router_y = validate_normalized_point(
                payload.get("norm_x"), payload.get("norm_y")
            )
        except FloorplanError as exc:
            if request.is_json:
                return jsonify({"error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(url_for("heatmap.heatmap_page", survey_id=survey.id))

    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        if request.is_json:
            return jsonify({"error": "The router position could not be saved."}), 500
        flash("The router position could not be saved.", "error")
    else:
        if request.is_json:
            return jsonify(
                {
                    "ok": True,
                    "router": (
                        {"x": survey.router_x, "y": survey.router_y}
                        if survey.has_router
                        else None
                    ),
                }
            )
        flash("Router/access-point marker updated.", "success")
    return redirect(url_for("heatmap.heatmap_page", survey_id=survey.id))


@survey_bp.route("/floorplans/<path:filename>")
def floorplan_file(filename: str):
    """Serve a sanitized floor-plan image from the upload folder."""
    folder = _upload_folder()
    path = floorplan_file_path(filename, folder)
    if path is None or not path.is_file():
        return render_template("errors/404.html"), 404
    return send_from_directory(folder, filename, max_age=3600)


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
    floorplan_image = survey.floorplan_image
    try:
        db.session.delete(survey)  # measurements are removed with the survey
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not delete survey %s", survey_id)
        flash("The survey could not be deleted because of a database error.", "error")
    else:
        delete_floorplan_image(floorplan_image, _upload_folder())
        flash(f"Survey '{name}' and all of its measurements were deleted.", "success")
    return redirect(url_for("survey.list_surveys_page"))
