"""Application settings: signal thresholds and coverage-score weights."""

from __future__ import annotations

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from services.settings_store import (
    current_score_config,
    current_thresholds,
    parse_score_config_form,
    parse_thresholds_form,
    save_score_config,
    save_thresholds,
)

settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings", methods=["GET", "POST"])
def settings_page():
    threshold_errors: dict[str, str] = {}
    score_errors: dict[str, str] = {}

    if request.method == "POST":
        action = request.form.get("action")
        if action == "thresholds":
            thresholds, threshold_errors = parse_thresholds_form(request.form)
            if thresholds is not None:
                save_thresholds(thresholds)
                flash("Signal thresholds updated. All heatmaps and scores now use them.", "success")
                return redirect(url_for("settings.settings_page"))
            flash("Please correct the signal thresholds.", "error")
        elif action == "score":
            config, score_errors = parse_score_config_form(request.form)
            if config is not None:
                save_score_config(config)
                flash("ColdSpot Coverage Score settings updated.", "success")
                return redirect(url_for("settings.settings_page"))
            flash("Please correct the coverage-score settings.", "error")
        else:
            flash("Unknown settings action.", "error")

    return render_template(
        "settings.html",
        thresholds=current_thresholds(),
        score_config=current_score_config(),
        threshold_errors=threshold_errors,
        score_errors=score_errors,
        form=request.form if request.method == "POST" else {},
    )
