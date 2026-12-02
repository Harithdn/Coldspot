"""Dashboard: live Wi-Fi status and a summary of every survey."""

from __future__ import annotations

from flask import Blueprint, current_app, render_template

from services import wifi_scanner
from services.coverage import list_surveys, summarize_surveys
from services.scoring import compute_coverage_score
from services.settings_store import current_score_config
from services.signal_analyzer import CATEGORY_INFO, classify_signal
from services.wifi_scanner import WifiInfo

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/")
def index():
    thresholds = current_app.config["SIGNAL_THRESHOLDS"]

    # Wi-Fi is read only when the page is requested - there is no background scan.
    wifi = wifi_scanner.get_wifi_info(current_app.config["WIFI_COMMAND_TIMEOUT"])
    category = (
        classify_signal(wifi.signal_dbm, thresholds) if wifi.signal_dbm is not None else None
    )

    stats = summarize_surveys(list_surveys(), thresholds)
    score_config = current_score_config()
    scores = {
        item.survey.id: compute_coverage_score(item.survey, thresholds, score_config)
        for item in stats
    }
    available_scores = [score.score for score in scores.values() if score.available]
    average_score = (
        round(sum(available_scores) / len(available_scores), 1)
        if available_scores
        else None
    )

    dead_zones = [
        {"survey": item.survey, "zone": zone}
        for item in stats
        for zone in item.analysis.dead_zones
    ]
    dead_zones.sort(key=lambda entry: entry["zone"].avg_dbm)  # worst signal first

    dead_cell_count = sum(item.dead_cell_count for item in stats)
    weak_cell_count = sum(item.weak_cell_count for item in stats)
    recent_limit = current_app.config["RECENT_LIMIT"]
    return render_template(
        "dashboard.html",
        wifi=wifi,
        wifi_category=CATEGORY_INFO[category] if category else None,
        network_name=wifi.ssid or "Not connected",
        network_sub=wifi.bssid
        or ("Wi-Fi information unavailable" if wifi.error else "No network"),
        signal_value=_signal_value(wifi),
        signal_sub=_signal_source(wifi),
        dead_zone_sub=(
            f"{dead_cell_count} dead-zone cell{'' if dead_cell_count == 1 else 's'} · "
            f"{weak_cell_count} weak cell{'' if weak_cell_count == 1 else 's'}"
        ),
        stats=stats[:recent_limit],
        scores=scores,
        average_score=average_score,
        scored_survey_count=len(available_scores),
        survey_count=len(stats),
        measurement_count=sum(item.measurement_count for item in stats),
        dead_zone_count=len(dead_zones),
        dead_zones=dead_zones[:recent_limit],
    )


def _signal_value(wifi: WifiInfo) -> str:
    return f"{wifi.signal_dbm:.0f} dBm" if wifi.signal_dbm is not None else "No reading"


def _signal_source(wifi: WifiInfo) -> str:
    """Explain where the dBm value came from, or how to get one."""
    if wifi.signal_dbm is None:
        return "Connect to Wi-Fi to read the signal"
    origin = (
        "estimated from the percentage"
        if wifi.signal_dbm_estimated
        else "measured by the system"
    )
    if wifi.signal_percent is None:
        return origin
    return f"{wifi.signal_percent}% · {origin}"
