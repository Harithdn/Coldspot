"""Tests for the database models and the input validators."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError

from models.database import Measurement, Survey, db
from services.validators import (
    GridCoordinateError,
    validate_grid_coordinate,
    validate_survey_input,
)


@pytest.fixture
def session(app):
    """A database session that lives for the duration of one test."""
    with app.app_context():
        yield db.session


def make_survey(**overrides) -> Survey:
    values = {
        "name": "Computer Lab",
        "building": "Engineering Block",
        "floor": 2,
        "grid_width": 5,
        "grid_height": 5,
    }
    values.update(overrides)
    return Survey(**values)


def make_measurement(survey: Survey, x: int, y: int, signal_dbm: float, **overrides) -> Measurement:
    values = {
        "ssid": "CampusNet",
        "bssid": "00:11:22:33:44:55",
        "signal_percent": 72,
        "signal_dbm_estimated": True,
        "channel": 149,
        "ip_address": "192.168.1.25",
        "gateway": "192.168.1.1",
    }
    values.update(overrides)
    return Measurement(survey=survey, x=x, y=y, signal_dbm=signal_dbm, **values)


# ---------------------------------------------------------------------------
# Surveys
# ---------------------------------------------------------------------------


def test_survey_is_stored_with_a_creation_timestamp(session):
    survey = make_survey()
    session.add(survey)
    session.commit()

    assert survey.id is not None
    assert isinstance(survey.created_at, datetime)
    assert survey.total_cells == 25
    assert survey.to_dict()["name"] == "Computer Lab"
    assert survey.to_dict()["grid_width"] == 5


@pytest.mark.parametrize("width, height", [(0, 5), (5, 0), (-1, 3)])
def test_survey_grid_must_be_positive(session, width, height):
    with pytest.raises(ValueError):
        make_survey(grid_width=width, grid_height=height)


@pytest.mark.parametrize(
    "floor, label", [(2, "Floor 2"), (0, "Ground floor"), (-1, "Basement 1")]
)
def test_floor_label(session, floor, label):
    assert make_survey(floor=floor).floor_label == label


def test_survey_repr_is_readable(session):
    assert "Computer Lab" in repr(make_survey())


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------


def test_measurement_is_linked_to_its_survey(session):
    survey = make_survey()
    session.add(survey)
    session.commit()

    measurement = make_measurement(survey, 2, 3, -64.0)
    session.add(measurement)
    session.commit()

    assert measurement.survey_id == survey.id
    assert measurement.survey is survey
    assert survey.measurements == [measurement]
    assert isinstance(measurement.timestamp, datetime)

    data = measurement.to_dict()
    assert (data["x"], data["y"]) == (2, 3)
    assert data["signal_dbm"] == -64.0
    assert data["signal_percent"] == 72
    assert data["ssid"] == "CampusNet"
    assert data["gateway"] == "192.168.1.1"


def test_several_measurements_can_share_one_grid_cell(session):
    survey = make_survey()
    session.add(survey)
    session.commit()

    session.add_all(
        [
            make_measurement(survey, 2, 3, -60.0),
            make_measurement(survey, 2, 3, -70.0),
            make_measurement(survey, 2, 3, -65.0),
        ]
    )
    session.commit()

    stored = session.scalars(
        db.select(Measurement).where(Measurement.x == 2, Measurement.y == 3)
    ).all()
    assert len(stored) == 3
    assert len(survey.measurements) == 3


def test_measurement_coordinates_must_be_positive(session):
    survey = make_survey()
    session.add(survey)
    session.commit()

    with pytest.raises(ValueError):
        make_measurement(survey, 0, 1, -60.0)
    with pytest.raises(ValueError):
        make_measurement(survey, 1, -2, -60.0)


def test_database_rejects_non_positive_coordinates(session):
    survey = make_survey()
    session.add(survey)
    session.commit()

    with pytest.raises(IntegrityError):
        session.execute(
            db.text(
                "INSERT INTO measurements "
                "(survey_id, x, y, signal_dbm, signal_dbm_estimated, timestamp) "
                "VALUES (:survey_id, 0, 1, -50, 1, '2026-01-01 00:00:00')"
            ),
            {"survey_id": survey.id},
        )
    session.rollback()


def test_database_rejects_measurements_without_a_survey(session):
    with pytest.raises(IntegrityError):
        session.execute(
            db.text(
                "INSERT INTO measurements "
                "(survey_id, x, y, signal_dbm, signal_dbm_estimated, timestamp) "
                "VALUES (999, 1, 1, -50, 1, '2026-01-01 00:00:00')"
            )
        )
    session.rollback()


def test_deleting_a_survey_deletes_its_measurements(session):
    survey = make_survey()
    session.add(survey)
    session.commit()
    session.add_all(
        [
            make_measurement(survey, 1, 1, -60.0),
            make_measurement(survey, 1, 1, -62.0),
            make_measurement(survey, 4, 4, -90.0),
        ]
    )
    session.commit()
    assert session.scalar(db.select(db.func.count()).select_from(Measurement)) == 3

    session.delete(survey)
    session.commit()

    assert session.scalar(db.select(db.func.count()).select_from(Survey)) == 0
    assert session.scalar(db.select(db.func.count()).select_from(Measurement)) == 0


# ---------------------------------------------------------------------------
# Grid coordinate validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("x, y", [(1, 1), (5, 5), ("2", "3"), (" 4 ", "1"), (3, 2)])
def test_validate_grid_coordinate_accepts_cells_inside_the_grid(x, y):
    survey = make_survey(grid_width=5, grid_height=5)
    assert validate_grid_coordinate(survey, x, y) == (int(str(x).strip()), int(str(y).strip()))


@pytest.mark.parametrize(
    "x, y, message",
    [
        (0, 1, "Grid X coordinate must be between 1 and 5"),
        (6, 1, "Grid X coordinate must be between 1 and 5"),
        (1, 0, "Grid Y coordinate must be between 1 and 5"),
        (1, 6, "Grid Y coordinate must be between 1 and 5"),
        (-1, 1, "Grid X coordinate must be between 1 and 5"),
    ],
)
def test_validate_grid_coordinate_rejects_cells_outside_the_grid(x, y, message):
    with pytest.raises(GridCoordinateError, match=message):
        validate_grid_coordinate(make_survey(), x, y)


@pytest.mark.parametrize("x, y", [("a", "b"), ("2.5", "1"), (None, 1), (1, ""), (True, 1)])
def test_validate_grid_coordinate_rejects_non_integer_values(x, y):
    with pytest.raises(GridCoordinateError, match="must be a whole number"):
        validate_grid_coordinate(make_survey(), x, y)


# ---------------------------------------------------------------------------
# Survey form validation
# ---------------------------------------------------------------------------

VALID_FORM = {
    "name": "Computer Lab",
    "building": "Engineering Block",
    "floor": "2",
    "grid_width": "5",
    "grid_height": "5",
}


def test_validate_survey_input_cleans_valid_input():
    cleaned, errors = validate_survey_input({**VALID_FORM, "name": "  Computer Lab  "}, 25)

    assert errors == {}
    assert cleaned == {
        "name": "Computer Lab",
        "building": "Engineering Block",
        "floor": 2,
        "grid_width": 5,
        "grid_height": 5,
    }


@pytest.mark.parametrize(
    "changes, field, message",
    [
        ({"name": "   "}, "name", "Survey name is required."),
        ({"name": "x" * 101}, "name", "100 characters or fewer"),
        ({"building": ""}, "building", "Building name is required."),
        ({"floor": "two"}, "floor", "Floor must be a whole number"),
        ({"floor": ""}, "floor", "Floor must be a whole number"),
        ({"floor": "500"}, "floor", "Floor must be a whole number"),
        ({"grid_width": "0"}, "grid_width", "Grid width must be a whole number between 1 and 25."),
        ({"grid_width": "26"}, "grid_width", "Grid width must be a whole number between 1 and 25."),
        (
            {"grid_height": "2.5"},
            "grid_height",
            "Grid height must be a whole number between 1 and 25.",
        ),
        (
            {"grid_height": "abc"},
            "grid_height",
            "Grid height must be a whole number between 1 and 25.",
        ),
    ],
)
def test_validate_survey_input_reports_problems(changes, field, message):
    cleaned, errors = validate_survey_input({**VALID_FORM, **changes}, 25)

    assert field in errors
    assert message in errors[field]
    # The value the user typed is kept (trimmed) so the form can be shown again.
    assert cleaned[field] == changes[field].strip()


def test_validate_survey_input_reports_every_problem_at_once():
    _, errors = validate_survey_input(
        {"name": "", "building": "", "floor": "x", "grid_width": "0", "grid_height": "0"}, 25
    )
    assert set(errors) == {"name", "building", "floor", "grid_width", "grid_height"}


def test_validate_survey_input_honours_the_maximum_grid_size():
    _, errors = validate_survey_input({**VALID_FORM, "grid_width": "12"}, 10)
    assert "between 1 and 10" in errors["grid_width"]
