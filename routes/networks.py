"""Multiple Wi-Fi network comparison page and API."""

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
from services import wifi_scanner
from services.coverage import list_surveys
from services.networks import (
    compare_network_summaries,
    find_summary,
    group_measurements,
    identity_for_nearby,
    identity_for_wifi,
    survey_network_summaries,
)
from services.settings_store import current_score_config

networks_bp = Blueprint("networks", __name__)


def _selected_survey(surveys):
    requested_id = request.args.get("survey_id", type=int)
    survey = next((item for item in surveys if item.id == requested_id), None)
    if requested_id is not None and survey is None:
        flash("That survey does not exist. Showing the most recent survey instead.", "error")
    return survey or surveys[0]


def _record_url(survey: Survey, ssid: str | None, bssid: str | None) -> str:
    return url_for(
        "measurement.measure_page",
        survey_id=survey.id,
        target_ssid=ssid or "",
        target_bssid=bssid or "",
    )


def _nearby_rows(scan_result, groups, current_wifi, survey):
    rows = []
    for network in scan_result.networks:
        identity = identity_for_nearby(network)
        recorded = groups.get(identity.key)
        rows.append(
            {
                "network": network,
                "identity": identity,
                "measurement_count": len(recorded[1]) if recorded else 0,
                "recorded": recorded is not None,
                "is_current": identity.key == identity_for_wifi(current_wifi).key,
                "record_url": _record_url(survey, identity.ssid, identity.bssid),
            }
        )
    rows.sort(
        key=lambda row: (
            not row["is_current"],
            not row["recorded"],
            -(row["network"].signal_dbm or -999),
            row["identity"].key,
        )
    )
    return rows


@networks_bp.route("/networks")
def networks_page():
    surveys = list_surveys()
    if not surveys:
        return render_template(
            "networks.html", surveys=[], survey=None, summaries=[], comparison=None
        )

    survey = _selected_survey(surveys)
    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    config = current_score_config()
    summaries = survey_network_summaries(survey, thresholds, config)

    first_key = request.args.get("first")
    second_key = request.args.get("second")
    if first_key is None and summaries:
        first_key = summaries[0].identity.key
    if second_key is None and len(summaries) > 1:
        second_key = summaries[1].identity.key
    first = find_summary(summaries, first_key)
    second = find_summary(summaries, second_key)
    comparison = compare_network_summaries(first, second, survey)

    current_wifi = wifi_scanner.get_wifi_info(current_app.config["WIFI_COMMAND_TIMEOUT"])
    scan_requested = request.args.get("scan") == "1"
    scan_result = None
    nearby_rows = []
    if scan_requested:
        scan_result = wifi_scanner.get_nearby_networks(
            current_app.config["WIFI_COMMAND_TIMEOUT"]
        )
        groups = group_measurements(survey.measurements)
        nearby_rows = _nearby_rows(scan_result, groups, current_wifi, survey)

    return render_template(
        "networks.html",
        surveys=surveys,
        survey=survey,
        summaries=summaries,
        first=first,
        second=second,
        comparison=comparison,
        current_wifi=current_wifi,
        current_identity=identity_for_wifi(current_wifi),
        scan_requested=scan_requested,
        scan_result=scan_result,
        nearby_rows=nearby_rows,
        record_urls={
            summary.identity.key: _record_url(
                survey, summary.identity.ssid, summary.identity.bssid
            )
            for summary in summaries
        },
    )


@networks_bp.route("/api/networks")
def networks_data():
    survey_id = request.args.get("survey_id", type=int)
    survey = db.session.get(Survey, survey_id) if survey_id is not None else None
    if survey is None:
        return jsonify({"error": "Survey not found."}), 404

    thresholds = current_app.config["SIGNAL_THRESHOLDS"]
    config = current_score_config()
    summaries = survey_network_summaries(survey, thresholds, config)
    first = find_summary(summaries, request.args.get("first"))
    second = find_summary(summaries, request.args.get("second"))
    return jsonify(
        {
            "survey": survey.to_dict(),
            "networks": [summary.to_dict() for summary in summaries],
            "comparison": compare_network_summaries(first, second, survey),
        }
    )


@networks_bp.route("/api/networks/nearby")
def nearby_networks_data():
    result = wifi_scanner.get_nearby_networks(
        current_app.config["WIFI_COMMAND_TIMEOUT"]
    )
    return jsonify(result.to_dict())
