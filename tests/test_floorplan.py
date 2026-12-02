"""Phase 2 tests: floor-plan upload validation, coordinates and mapping."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from models.database import Measurement, Survey, db
from services.floorplan import (
    FloorplanError,
    delete_floorplan_image,
    floorplan_file_path,
    format_position,
    grid_to_normalized,
    normalize_pixel,
    normalized_to_grid,
    save_floorplan_image,
    validate_normalized_point,
)
from tests.conftest import make_image_bytes


class _Upload:
    """Minimal stand-in for ``werkzeug.FileStorage`` used by the service tests."""

    def __init__(self, data: bytes, filename: str):
        self.filename = filename
        self._stream = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def save(self, destination):  # pragma: no cover - not used by the service
        raise AssertionError("The service must not call FileStorage.save")


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------


def test_normalize_pixel_maps_corners_to_unit_range():
    assert normalize_pixel(0, 0, 400, 300) == (0.0, 0.0)
    assert normalize_pixel(400, 300, 400, 300) == (1.0, 1.0)
    assert normalize_pixel(200, 150, 400, 300) == (0.5, 0.5)


def test_normalize_pixel_is_independent_of_image_size():
    """The same relative screen position must survive an image resize."""
    small = normalize_pixel(50, 25, 200, 100)
    large = normalize_pixel(1000, 500, 4000, 2000)
    assert small == large == (0.25, 0.25)


@pytest.mark.parametrize(
    "pixel_x, pixel_y, width, height",
    [(-1, 10, 100, 100), (10, 101, 100, 100), (10, 10, 0, 100), (10, 10, 100, -5)],
)
def test_normalize_pixel_rejects_points_outside_the_image(pixel_x, pixel_y, width, height):
    with pytest.raises(FloorplanError):
        normalize_pixel(pixel_x, pixel_y, width, height)


@pytest.mark.parametrize("value", ["abc", None, True, float("nan"), float("inf")])
def test_normalize_pixel_rejects_non_numbers(value):
    with pytest.raises(FloorplanError):
        normalize_pixel(value, 10, 100, 100)


@pytest.mark.parametrize("x, y", [(-0.1, 0.5), (0.5, 1.1), ("abc", 0.5), (None, 0.5)])
def test_validate_normalized_point_rejects_out_of_range_values(x, y):
    with pytest.raises(FloorplanError):
        validate_normalized_point(x, y)


def test_validate_normalized_point_accepts_boundaries():
    assert validate_normalized_point("0", "1") == (0.0, 1.0)


def test_normalized_to_grid_maps_corners_and_centres():
    assert normalized_to_grid(0.0, 0.0, 5, 5) == (1, 1)
    assert normalized_to_grid(1.0, 1.0, 5, 5) == (5, 5)
    assert normalized_to_grid(0.5, 0.5, 5, 5) == (3, 3)
    # Just past a cell boundary moves into the next cell.
    assert normalized_to_grid(0.21, 0.0, 5, 5) == (2, 1)


def test_grid_to_normalized_returns_cell_centres():
    assert grid_to_normalized(1, 1, 5, 5) == (0.1, 0.1)
    assert grid_to_normalized(5, 5, 5, 5) == (0.9, 0.9)


def test_grid_and_normalized_conversions_round_trip():
    for x in range(1, 6):
        for y in range(1, 6):
            nx, ny = grid_to_normalized(x, y, 5, 5)
            assert normalized_to_grid(nx, ny, 5, 5) == (x, y)


def test_format_position_uses_metres_when_dimensions_exist():
    assert format_position(0.5, 0.25, 20, 10) == "10.0 m, 2.5 m"
    assert format_position(0.5, 0.25) == "50.0%, 25.0%"
    assert format_position(None, 0.25) == "Unknown position"


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------


@pytest.fixture
def upload_dir(tmp_path):
    folder = tmp_path / "uploads"
    folder.mkdir()
    return folder


def test_png_upload_is_saved_as_an_image(upload_dir):
    image = save_floorplan_image(
        _Upload(make_image_bytes("PNG"), "my plan.png"), upload_dir, 4_000_000, 2000
    )

    assert image.width_px == 400
    assert image.height_px == 300
    assert image.original_name == "my plan.png"
    saved = upload_dir / image.filename
    assert saved.is_file()
    with Image.open(saved) as stored:
        assert stored.size == (400, 300)


def test_jpeg_upload_is_saved_as_an_image(upload_dir):
    image = save_floorplan_image(
        _Upload(make_image_bytes("JPEG"), "plan.JPEG"), upload_dir, 4_000_000, 2000
    )
    assert image.filename.endswith(".jpg")


def test_large_images_are_scaled_down_by_pillow(upload_dir):
    image = save_floorplan_image(
        _Upload(make_image_bytes("PNG", size=(3000, 1200)), "big.png"),
        upload_dir,
        8_000_000,
        1000,
    )
    assert max(image.width_px, image.height_px) == 1000


def test_stored_filename_cannot_escape_the_upload_folder(upload_dir):
    image = save_floorplan_image(
        _Upload(make_image_bytes("PNG"), "../../etc/passwd.png"),
        upload_dir,
        4_000_000,
        2000,
    )
    assert "/" not in image.filename and ".." not in image.filename
    assert (upload_dir / image.filename).is_file()
    # Only the display label keeps the original (sanitized) name.
    assert image.original_name == "passwd.png"


@pytest.mark.parametrize("filename", ["plan.gif", "plan.svg", "plan.php", "plan", "plan.exe"])
def test_unsafe_extensions_are_rejected(upload_dir, filename):
    with pytest.raises(FloorplanError, match="PNG, JPG or JPEG"):
        save_floorplan_image(_Upload(make_image_bytes("PNG"), filename), upload_dir, 4_000_000, 2000)


def test_a_renamed_text_file_is_rejected(upload_dir):
    fake = b"<html><script>alert('xss')</script></html>"
    with pytest.raises(FloorplanError):
        save_floorplan_image(_Upload(fake, "plan.png"), upload_dir, 4_000_000, 2000)
    assert list(upload_dir.iterdir()) == []


def test_a_truncated_image_is_rejected(upload_dir):
    data = make_image_bytes("PNG")
    with pytest.raises(FloorplanError):
        save_floorplan_image(_Upload(data[:40], "plan.png"), upload_dir, 4_000_000, 2000)


def test_empty_uploads_are_rejected(upload_dir):
    with pytest.raises(FloorplanError, match="empty"):
        save_floorplan_image(_Upload(b"", "plan.png"), upload_dir, 4_000_000, 2000)


def test_oversized_uploads_are_rejected(upload_dir):
    data = make_image_bytes("PNG", size=(1200, 1200))
    with pytest.raises(FloorplanError, match="too large"):
        save_floorplan_image(_Upload(data, "plan.png"), upload_dir, 1024, 2000)
    assert list(upload_dir.iterdir()) == []


def test_float_values_are_rejected_as_coordinates():
    with pytest.raises(FloorplanError):
        validate_normalized_point(float("nan"), 0.5)


# ---------------------------------------------------------------------------
# File helpers
# ---------------------------------------------------------------------------


def test_floorplan_file_path_refuses_traversal(upload_dir):
    assert floorplan_file_path("../secret.png", upload_dir) is None
    assert floorplan_file_path("plan.txt", upload_dir) is None
    assert floorplan_file_path(None, upload_dir) is None
    assert floorplan_file_path("plan.png", upload_dir) == upload_dir / "plan.png"


def test_delete_floorplan_image_handles_missing_and_unsafe_names(upload_dir):
    data = make_image_bytes("PNG")
    image = save_floorplan_image(_Upload(data, "plan.png"), upload_dir, 4_000_000, 2000)

    assert delete_floorplan_image("../plan.png", upload_dir) is False
    assert delete_floorplan_image("missing.png", upload_dir) is False
    assert delete_floorplan_image(image.filename, upload_dir) is True
    assert not (upload_dir / image.filename).exists()


# ---------------------------------------------------------------------------
# Routes: uploading and measuring on a floor plan
# ---------------------------------------------------------------------------


def _floorplan_survey(make_survey, **overrides) -> int:
    values = {
        "mapping_mode": "floorplan",
        "floorplan_width_m": 20.0,
        "floorplan_height_m": 10.0,
    }
    values.update(overrides)
    return make_survey(**values)


def upload_plan(client, survey_id: int, filename: str = "plan.png", data: bytes | None = None):
    return client.post(
        f"/surveys/{survey_id}/floorplan",
        data={
            "floorplan_image": (io.BytesIO(data or make_image_bytes("PNG")), filename),
            "floorplan_width_m": "20",
            "floorplan_height_m": "10",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_uploading_a_floor_plan_stores_it_and_switches_the_mode(app, client, make_survey):
    survey_id = make_survey(mapping_mode="grid")

    response = upload_plan(client, survey_id)
    assert response.status_code == 200
    assert b"Floor plan uploaded" in response.data

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.mapping_mode == "floorplan"
        assert survey.has_floorplan
        assert survey.floorplan_original_name == "plan.png"
        assert survey.floorplan_width_m == 20.0
        assert survey.floorplan_height_m == 10.0
        assert survey.floorplan_image.endswith((".png", ".jpg"))


def test_uploaded_floor_plan_is_served_by_its_route(app, client, make_survey):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        filename = survey.floorplan_image

    response = client.get(f"/surveys/floorplans/{filename}")
    assert response.status_code == 200
    assert response.mimetype in {"image/png", "image/jpeg"}

    assert client.get("/surveys/floorplans/..%2Fapp.py").status_code == 404
    assert client.get("/surveys/floorplans/missing.png").status_code == 404


def test_invalid_upload_shows_an_error_and_keeps_the_survey(app, client, make_survey):
    survey_id = make_survey(mapping_mode="grid")
    response = upload_plan(client, survey_id, filename="plan.gif")

    assert b"PNG, JPG or JPEG" in response.data
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.floorplan_image is None
        assert survey.mapping_mode == "grid"


def test_a_fake_image_upload_is_rejected(make_survey, client):
    survey_id = _floorplan_survey(make_survey)
    response = upload_plan(client, survey_id, data=b"not an image at all")

    assert b"not a readable PNG or JPEG image" in response.data


def test_uploading_without_a_file_explains_the_problem(make_survey, client):
    survey_id = _floorplan_survey(make_survey)
    response = client.post(
        f"/surveys/{survey_id}/floorplan",
        data={"floorplan_width_m": "20", "floorplan_height_m": "10"},
        follow_redirects=True,
    )
    assert b"Choose a PNG, JPG or JPEG" in response.data


def test_upload_rejects_invalid_dimensions(make_survey, client, app):
    survey_id = _floorplan_survey(make_survey)
    response = client.post(
        f"/surveys/{survey_id}/floorplan",
        data={
            "floorplan_image": (io.BytesIO(make_image_bytes("PNG")), "plan.png"),
            "floorplan_width_m": "0",
            "floorplan_height_m": "abc",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Floor-plan width" in response.data
    with app.app_context():
        assert db.session.get(Survey, survey_id).floorplan_image is None


def test_floorplan_measurement_is_stored_with_normalized_coordinates(
    app, client, make_survey, fake_wifi
):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)

    response = client.post(
        "/measure/floorplan",
        data={"survey_id": str(survey_id), "norm_x": "0.25", "norm_y": "0.75"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Recorded" in response.data

    with app.app_context():
        measurement = db.session.scalars(db.select(Measurement)).one()
        assert measurement.norm_x == pytest.approx(0.25)
        assert measurement.norm_y == pytest.approx(0.75)
        # The matching reference-grid cell is stored too, so grid analytics
        # and Phase 1 pages continue to work.
        assert (measurement.x, measurement.y) == (2, 4)
        assert measurement.signal_dbm == -64.0
        assert measurement.frequency_mhz is None  # not reported by the fake OS
        assert measurement.security is None


def test_floorplan_measurement_is_rejected_outside_the_image(
    app, client, make_survey, fake_wifi, measurement_count
):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)

    response = client.post(
        "/measure/floorplan",
        data={"survey_id": str(survey_id), "norm_x": "1.4", "norm_y": "0.5"},
        follow_redirects=True,
    )
    assert b"between 0 and 1" in response.data
    assert measurement_count() == 0


def test_floorplan_measurement_needs_an_uploaded_plan(
    app, client, make_survey, fake_wifi, measurement_count
):
    survey_id = make_survey(mapping_mode="floorplan")
    response = client.post(
        "/measure/floorplan",
        data={"survey_id": str(survey_id), "norm_x": "0.5", "norm_y": "0.5"},
        follow_redirects=True,
    )
    assert b"Upload a floor plan" in response.data
    assert measurement_count() == 0


def test_router_marker_can_be_placed_moved_and_cleared(app, client, make_survey):
    survey_id = _floorplan_survey(make_survey)

    response = client.post(
        f"/surveys/{survey_id}/router", json={"norm_x": 0.4, "norm_y": 0.6}
    )
    assert response.status_code == 200
    assert response.get_json()["router"] == {"x": 0.4, "y": 0.6}

    client.post(f"/surveys/{survey_id}/router", json={"norm_x": 0.2, "norm_y": 0.8})
    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert (survey.router_x, survey.router_y) == (0.2, 0.8)

    response = client.post(f"/surveys/{survey_id}/router", json={"clear": True})
    assert response.get_json()["router"] is None
    with app.app_context():
        assert db.session.get(Survey, survey_id).has_router is False


def test_router_marker_rejects_invalid_coordinates(make_survey, client):
    survey_id = _floorplan_survey(make_survey)
    response = client.post(
        f"/surveys/{survey_id}/router", json={"norm_x": 2, "norm_y": 0.5}
    )
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_deleting_the_plan_keeps_the_measurements(app, client, make_survey, add_measurement):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)
    add_measurement(survey_id, x=2, y=4, signal_dbm=-70.0, norm_x=0.25, norm_y=0.75)

    response = client.post(f"/surveys/{survey_id}/floorplan/delete", follow_redirects=True)
    assert b"Floor-plan image removed" in response.data

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.floorplan_image is None
        assert survey.has_router is False
        assert len(survey.measurements) == 1
        assert survey.measurements[0].norm_x == pytest.approx(0.25)


def test_floorplan_api_describes_points_and_estimates(app, client, make_survey, add_measurement):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)
    add_measurement(survey_id, x=1, y=1, signal_dbm=-45.0, norm_x=0.1, norm_y=0.1)
    add_measurement(survey_id, x=2, y=1, signal_dbm=-80.0, norm_x=0.3, norm_y=0.1)

    payload = client.get(f"/api/surveys/{survey_id}/floorplan").get_json()

    assert payload["floorplan"]["has_image"] is True
    assert payload["floorplan"]["image_url"].startswith("/surveys/floorplans/")
    assert payload["summary"]["measured_points"] == 2
    assert payload["summary"]["dead_points"] == 0
    assert len(payload["points"]) == 2
    assert payload["points"][0]["category"] in {"excellent", "good", "fair", "weak", "dead_zone"}
    assert any("estimated" in note for note in payload["notes"])


def test_floorplan_api_ignores_grid_only_measurements(make_survey, client, add_measurement):
    survey_id = _floorplan_survey(make_survey)
    add_measurement(survey_id, x=1, y=1, signal_dbm=-45.0)

    payload = client.get(f"/api/surveys/{survey_id}/floorplan").get_json()
    assert payload["points"] == []
    assert payload["summary"]["measured_points"] == 0


def test_floorplan_page_requires_an_uploaded_image(make_survey, client):
    survey_id = _floorplan_survey(make_survey)
    html = client.get(f"/heatmap?survey_id={survey_id}").get_data(as_text=True)
    assert "No floor plan uploaded" in html
    assert "floorplan.js" not in html


def test_floorplan_page_renders_the_interactive_map(make_survey, client):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)

    html = client.get(f"/heatmap?survey_id={survey_id}").get_data(as_text=True)
    assert "data-floorplan" in html
    assert "floorplan.js" in html
    assert "Place / move router" in html
    assert "Heatmap overlay" in html
    assert "Measurement points" in html


def test_survey_with_missing_image_file_still_renders(app, client, make_survey):
    """A database row can point at a file that was removed from disk."""
    survey_id = _floorplan_survey(make_survey, floorplan_image="floorplan-gone.jpg")

    response = client.get(f"/heatmap?survey_id={survey_id}")
    assert response.status_code == 200
    assert b"No floor plan uploaded" in response.data

    payload = client.get(f"/api/surveys/{survey_id}/floorplan").get_json()
    assert payload["floorplan"]["has_image"] is False
    assert payload["floorplan"]["image_url"] is None


# ---------------------------------------------------------------------------
# Editing a survey's floor plan
# ---------------------------------------------------------------------------


def test_edit_form_uploads_a_floor_plan_in_one_step(app, client, make_survey):
    survey_id = make_survey(mapping_mode="grid")

    response = client.post(
        f"/surveys/{survey_id}/edit",
        data={
            "name": "Computer Lab",
            "building": "Engineering Block",
            "floor": "2",
            "grid_width": "5",
            "grid_height": "5",
            "mapping_mode": "floorplan",
            "floorplan_width_m": "9",
            "floorplan_height_m": "6",
            "floorplan_image": (io.BytesIO(make_image_bytes("JPEG")), "plan.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"was updated" in response.data

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.mapping_mode == "floorplan"
        assert survey.has_floorplan
        assert survey.floorplan_original_name == "plan.jpg"
        assert survey.floorplan_width_m == 9.0


def test_replacing_a_floor_plan_removes_the_old_file(app, client, make_survey, tmp_path):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)
    with app.app_context():
        first = db.session.get(Survey, survey_id).floorplan_image

    upload_plan(client, survey_id, filename="second.png")
    with app.app_context():
        second = db.session.get(Survey, survey_id).floorplan_image

    upload_folder = app.config["UPLOAD_FOLDER"]
    assert second != first
    assert (upload_folder / second).is_file()
    assert not (upload_folder / first).exists()


def test_a_rejected_replacement_keeps_the_existing_plan(app, client, make_survey):
    survey_id = _floorplan_survey(make_survey)
    upload_plan(client, survey_id)
    with app.app_context():
        original = db.session.get(Survey, survey_id).floorplan_image

    response = upload_plan(client, survey_id, filename="broken.png", data=b"not an image")
    assert b"not a readable PNG or JPEG image" in response.data

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.floorplan_image == original
        assert (app.config["UPLOAD_FOLDER"] / original).is_file()


def test_an_invalid_form_does_not_change_the_survey(app, client, make_survey):
    survey_id = make_survey(name="Keep me")

    response = client.post(
        f"/surveys/{survey_id}/edit",
        data={
            "name": "   ",
            "building": "Engineering Block",
            "floor": "2",
            "grid_width": "5",
            "grid_height": "5",
            "mapping_mode": "floorplan",
            "floorplan_image": (io.BytesIO(make_image_bytes("PNG")), "plan.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 400

    with app.app_context():
        survey = db.session.get(Survey, survey_id)
        assert survey.name == "Keep me"
        assert survey.mapping_mode == "grid"
        assert survey.floorplan_image is None


def test_attaching_an_image_requires_floorplan_mapping(app, client, make_survey):
    survey_id = make_survey(mapping_mode="grid")
    response = client.post(
        f"/surveys/{survey_id}/edit",
        data={
            "name": "Computer Lab",
            "building": "Engineering Block",
            "floor": "2",
            "grid_width": "5",
            "grid_height": "5",
            "mapping_mode": "grid",
            "floorplan_image": (io.BytesIO(make_image_bytes("PNG")), "plan.png"),
        },
        content_type="multipart/form-data",
    )
    assert b"Choose floor-plan-based mapping" in response.data
    with app.app_context():
        assert db.session.get(Survey, survey_id).floorplan_image is None


def test_creating_a_survey_with_a_floor_plan_in_one_step(app, client):
    response = client.post(
        "/surveys/new",
        data={
            "name": "Direct plan",
            "building": "Block B",
            "floor": "1",
            "grid_width": "6",
            "grid_height": "4",
            "mapping_mode": "floorplan",
            "floorplan_width_m": "15",
            "floorplan_height_m": "10",
            "floorplan_image": (io.BytesIO(make_image_bytes("PNG")), "plan.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"created" in response.data

    with app.app_context():
        survey = db.session.scalar(db.select(Survey))
        assert survey.mapping_mode == "floorplan"
        assert survey.has_floorplan
        assert (app.config["UPLOAD_FOLDER"] / survey.floorplan_image).is_file()


def test_creating_a_survey_with_a_bad_image_saves_nothing(app, client):
    response = client.post(
        "/surveys/new",
        data={
            "name": "Bad plan",
            "building": "Block B",
            "floor": "1",
            "grid_width": "6",
            "grid_height": "4",
            "mapping_mode": "floorplan",
            "floorplan_image": (io.BytesIO(b"<script>alert(1)</script>"), "plan.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert b"not a readable PNG or JPEG image" in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Survey)) == 0
