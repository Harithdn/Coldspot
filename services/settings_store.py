"""Persistent application settings (signal thresholds and score weights)."""

from __future__ import annotations

import json
from typing import Any

from flask import Flask, current_app
from sqlalchemy.exc import SQLAlchemyError

from models.database import Setting, db
from services.scoring import CoverageScoreConfig
from services.signal_analyzer import SignalThresholds

THRESHOLDS_KEY = "signal_thresholds"
SCORE_CONFIG_KEY = "coverage_score_config"


def get_json(key: str, default: Any = None) -> Any:
    try:
        setting = db.session.get(Setting, key)
    except SQLAlchemyError:
        db.session.rollback()
        return default
    if setting is None:
        return default
    try:
        return json.loads(setting.value)
    except (TypeError, ValueError):
        return default


def set_json(key: str, value: Any) -> None:
    setting = db.session.get(Setting, key)
    if setting is None:
        setting = Setting(key=key, value=json.dumps(value))
        db.session.add(setting)
    else:
        setting.value = json.dumps(value)
    db.session.commit()


def load_settings(app: Flask) -> None:
    """Load persisted settings into ``app.config`` (called at start-up)."""
    with app.app_context():
        stored_thresholds = get_json(THRESHOLDS_KEY)
        if isinstance(stored_thresholds, dict):
            try:
                app.config["SIGNAL_THRESHOLDS"] = SignalThresholds(
                    **{
                        key: float(stored_thresholds[key])
                        for key in (
                            "excellent_min",
                            "good_min",
                            "fair_min",
                            "weak_min",
                        )
                        if key in stored_thresholds
                    }
                )
            except (TypeError, ValueError):
                app.logger.warning("Ignoring invalid stored signal thresholds.")

        stored_score = get_json(SCORE_CONFIG_KEY)
        base = {
            **app.config.get("COVERAGE_SCORE_WEIGHTS", {}),
            "dead_penalty": app.config.get("COVERAGE_SCORE_DEAD_PENALTY", 0.5),
            "min_measurements": app.config.get("MIN_MEASUREMENTS_FOR_SCORE", 3),
            "min_locations": app.config.get("MIN_LOCATIONS_FOR_SCORE", 2),
        }
        if isinstance(stored_score, dict):
            base.update(stored_score)
        try:
            app.config["COVERAGE_SCORE_CONFIG"] = CoverageScoreConfig.from_mapping(base)
        except (TypeError, ValueError):
            app.logger.warning("Ignoring invalid stored coverage score settings.")
            app.config["COVERAGE_SCORE_CONFIG"] = CoverageScoreConfig()


def save_thresholds(thresholds: SignalThresholds) -> None:
    """Persist thresholds and make them active immediately."""
    set_json(THRESHOLDS_KEY, thresholds.as_dict())
    current_app.config["SIGNAL_THRESHOLDS"] = thresholds


def save_score_config(config: CoverageScoreConfig) -> None:
    set_json(SCORE_CONFIG_KEY, config.as_dict())
    current_app.config["COVERAGE_SCORE_CONFIG"] = config


def current_thresholds() -> SignalThresholds:
    return current_app.config["SIGNAL_THRESHOLDS"]


def current_score_config() -> CoverageScoreConfig:
    config = current_app.config.get("COVERAGE_SCORE_CONFIG")
    if isinstance(config, CoverageScoreConfig):
        return config
    return CoverageScoreConfig(
        **{
            "signal_quality": current_app.config.get(
                "COVERAGE_SCORE_WEIGHTS", {}
            ).get("signal_quality", 0.45),
            "acceptable_coverage": current_app.config.get(
                "COVERAGE_SCORE_WEIGHTS", {}
            ).get("acceptable_coverage", 0.35),
            "weak_concentration": current_app.config.get(
                "COVERAGE_SCORE_WEIGHTS", {}
            ).get("weak_concentration", 0.20),
            "dead_penalty": current_app.config.get("COVERAGE_SCORE_DEAD_PENALTY", 0.5),
            "min_measurements": current_app.config.get("MIN_MEASUREMENTS_FOR_SCORE", 3),
            "min_locations": current_app.config.get("MIN_LOCATIONS_FOR_SCORE", 2),
        }
    )


def parse_thresholds_form(form: Any) -> tuple[SignalThresholds | None, dict[str, str]]:
    """Validate the settings form and return ``(thresholds, errors)``."""
    from services.validators import parse_float

    errors: dict[str, str] = {}
    values: dict[str, float] = {}
    for field, label in (
        ("excellent_min", "Excellent threshold"),
        ("good_min", "Good threshold"),
        ("fair_min", "Fair threshold"),
        ("weak_min", "Weak / dead-zone threshold"),
    ):
        raw = form.get(field, "")
        try:
            values[field] = parse_float(raw, label)
        except ValueError as exc:
            errors[field] = str(exc)
    if errors:
        return None, errors
    try:
        return SignalThresholds(**values), {}
    except ValueError as exc:
        return None, {"thresholds": str(exc)}


def parse_score_config_form(form: Any) -> tuple[CoverageScoreConfig | None, dict[str, str]]:
    """Validate score settings and return ``(config, errors)``."""
    from services.validators import parse_float, parse_int

    errors: dict[str, str] = {}
    values: dict[str, Any] = {}
    for field, label in (
        ("signal_quality", "Signal-quality weight"),
        ("acceptable_coverage", "Acceptable-coverage weight"),
        ("weak_concentration", "Weak-concentration weight"),
    ):
        try:
            values[field] = parse_float(form.get(field, ""), label, minimum=0.0)
        except ValueError as exc:
            errors[field] = str(exc)
    try:
        values["dead_penalty"] = parse_float(
            form.get("dead_penalty", ""), "Dead-zone penalty", minimum=0.0, maximum=1.0
        )
    except ValueError as exc:
        errors["dead_penalty"] = str(exc)
    for field, label in (
        ("min_measurements", "Minimum measurements"),
        ("min_locations", "Minimum locations"),
    ):
        try:
            values[field] = parse_int(form.get(field, ""), label, minimum=1, maximum=100)
        except ValueError as exc:
            errors[field] = str(exc)
    if errors:
        return None, errors
    try:
        return CoverageScoreConfig.from_mapping(values), {}
    except ValueError as exc:
        return None, {"score": str(exc)}
