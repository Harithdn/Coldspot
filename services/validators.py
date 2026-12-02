"""Input validation for surveys and grid coordinates.

Keeping these checks in one module means the web forms, the database models
and the tests all agree on what "valid" means.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

NAME_MAX_LENGTH = 100
FLOOR_MIN = -10
FLOOR_MAX = 200

_INTEGER_RE = re.compile(r"[+-]?\d+")


class GridCoordinateError(ValueError):
    """Raised when a coordinate does not point at a cell of the survey grid."""


def _parse_int(value: Any, label: str) -> int:
    """Accept an ``int`` or a string such as ``" 12 "``; reject anything else."""
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a whole number.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _INTEGER_RE.fullmatch(value.strip()):
        return int(value.strip())
    raise ValueError(f"{label} must be a whole number.")


def validate_grid_coordinate(survey: Any, x: Any, y: Any) -> tuple[int, int]:
    """Return ``(x, y)`` as integers or raise :class:`GridCoordinateError`.

    ``survey`` only needs ``grid_width`` and ``grid_height`` attributes.
    Coordinates are 1-based: ``1 <= x <= grid_width`` and
    ``1 <= y <= grid_height``.
    """
    try:
        x_value = _parse_int(x, "Grid X coordinate")
        y_value = _parse_int(y, "Grid Y coordinate")
    except ValueError as exc:
        raise GridCoordinateError(str(exc)) from exc

    if not 1 <= x_value <= survey.grid_width:
        raise GridCoordinateError(
            f"Grid X coordinate must be between 1 and {survey.grid_width} "
            f"for this survey (received {x_value})."
        )
    if not 1 <= y_value <= survey.grid_height:
        raise GridCoordinateError(
            f"Grid Y coordinate must be between 1 and {survey.grid_height} "
            f"for this survey (received {y_value})."
        )
    return x_value, y_value


def validate_survey_input(
    form: Mapping[str, Any], max_grid_size: int
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate the "create survey" form.

    Returns ``(cleaned_data, errors)``.  ``cleaned_data`` always contains every
    key so the form can be re-rendered; ``errors`` maps a field name to a
    message and is empty when the input is valid.
    """
    name = str(form.get("name", "") or "").strip()
    building = str(form.get("building", "") or "").strip()
    floor_raw = str(form.get("floor", "") or "").strip()
    width_raw = str(form.get("grid_width", "") or "").strip()
    height_raw = str(form.get("grid_height", "") or "").strip()

    cleaned: dict[str, Any] = {
        "name": name,
        "building": building,
        "floor": floor_raw,
        "grid_width": width_raw,
        "grid_height": height_raw,
    }
    errors: dict[str, str] = {}

    if not name:
        errors["name"] = "Survey name is required."
    elif len(name) > NAME_MAX_LENGTH:
        errors["name"] = f"Survey name must be {NAME_MAX_LENGTH} characters or fewer."

    if not building:
        errors["building"] = "Building name is required."
    elif len(building) > NAME_MAX_LENGTH:
        errors["building"] = f"Building name must be {NAME_MAX_LENGTH} characters or fewer."

    try:
        floor = _parse_int(floor_raw, "Floor")
        if not FLOOR_MIN <= floor <= FLOOR_MAX:
            raise ValueError
        cleaned["floor"] = floor
    except ValueError:
        errors["floor"] = (
            f"Floor must be a whole number between {FLOOR_MIN} and {FLOOR_MAX} "
            "(use 0 for the ground floor and -1 for the first basement)."
        )

    for field, label in (("grid_width", "Grid width"), ("grid_height", "Grid height")):
        try:
            size = _parse_int(cleaned[field], label)
            if not 1 <= size <= max_grid_size:
                raise ValueError
            cleaned[field] = size
        except ValueError:
            errors[field] = (
                f"{label} must be a whole number between 1 and {max_grid_size}."
            )

    return cleaned, errors
