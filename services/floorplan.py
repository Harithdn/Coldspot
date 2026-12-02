"""Floor-plan coordinates and safe image handling.

Coordinates are stored as normalized values in the inclusive range 0..1::

    norm_x = horizontal position / image width
    norm_y = vertical position / image height

Normalizing means a point keeps its physical meaning when the image is
resized.  The survey's reference grid is still populated for every floor-plan
measurement, so the Phase 1 grid analytics and exports remain useful.
"""

from __future__ import annotations

import io
import math
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from werkzeug.datastructures import FileStorage

ALLOWED_EXTENSIONS = frozenset({"png", "jpg", "jpeg"})
ALLOWED_PIL_FORMATS = frozenset({"PNG", "JPEG"})


class FloorplanError(ValueError):
    """Raised when a floor-plan image or coordinate is not acceptable."""


@dataclass(frozen=True)
class FloorplanImage:
    """A sanitized floor-plan image saved in the upload folder."""

    filename: str
    original_name: str
    width_px: int
    height_px: int


def parse_normalized(value: Any, label: str = "Coordinate") -> float:
    """Return a finite float in 0..1 or raise :class:`FloorplanError`."""
    if isinstance(value, bool) or value is None:
        raise FloorplanError(f"{label} must be a number between 0 and 1.")
    try:
        number = float(str(value).strip()) if isinstance(value, str) else float(value)
    except (TypeError, ValueError) as exc:
        raise FloorplanError(f"{label} must be a number between 0 and 1.") from exc
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise FloorplanError(f"{label} must be between 0 and 1.")
    return number


def validate_normalized_point(x: Any, y: Any) -> tuple[float, float]:
    """Validate a normalized ``(x, y)`` pair."""
    return parse_normalized(x, "X coordinate"), parse_normalized(y, "Y coordinate")


def normalize_pixel(
    pixel_x: Any, pixel_y: Any, width_px: Any, height_px: Any
) -> tuple[float, float]:
    """Convert a pixel position on an image to normalized coordinates.

    The top-left corner is ``(0, 0)`` and the bottom-right corner is
    ``(1, 1)``.  Positions outside the image are rejected rather than
    silently clamped, which keeps bad clicks from creating misleading points.
    """
    if any(isinstance(value, bool) for value in (pixel_x, pixel_y, width_px, height_px)):
        raise FloorplanError("Pixel coordinates and image size must be numbers.")
    try:
        width = float(width_px)
        height = float(height_px)
        x = float(pixel_x)
        y = float(pixel_y)
    except (TypeError, ValueError) as exc:
        raise FloorplanError("Pixel coordinates and image size must be numbers.") from exc
    if not all(math.isfinite(v) for v in (width, height, x, y)):
        raise FloorplanError("Pixel coordinates and image size must be finite.")
    if width <= 0 or height <= 0:
        raise FloorplanError("Image dimensions must be positive.")
    if not (0.0 <= x <= width and 0.0 <= y <= height):
        raise FloorplanError("The selected point is outside the floor-plan image.")
    return x / width, y / height


def normalized_to_grid(
    norm_x: float, norm_y: float, grid_width: int, grid_height: int
) -> tuple[int, int]:
    """Map a normalized point to its 1-based reference-grid cell.

    ``(0, 0)`` belongs to cell ``(1, 1)`` and ``(1, 1)`` to the last cell.
    """
    if grid_width < 1 or grid_height < 1:
        raise FloorplanError("Grid dimensions must be positive.")
    x, y = validate_normalized_point(norm_x, norm_y)
    column = min(grid_width, int(x * grid_width) + 1)
    row = min(grid_height, int(y * grid_height) + 1)
    return column, row


def grid_to_normalized(
    x: int, y: int, grid_width: int, grid_height: int
) -> tuple[float, float]:
    """Return the normalized centre of a 1-based grid cell."""
    if grid_width < 1 or grid_height < 1:
        raise FloorplanError("Grid dimensions must be positive.")
    if not (1 <= x <= grid_width and 1 <= y <= grid_height):
        raise FloorplanError("Grid coordinate is outside the survey.")
    return (x - 0.5) / grid_width, (y - 0.5) / grid_height


def format_position(
    norm_x: float | None,
    norm_y: float | None,
    width_m: float | None = None,
    height_m: float | None = None,
) -> str:
    """Human-readable floor-plan position, in metres when dimensions exist."""
    if norm_x is None or norm_y is None:
        return "Unknown position"
    if width_m and height_m:
        return f"{norm_x * width_m:.1f} m, {norm_y * height_m:.1f} m"
    return f"{norm_x * 100:.1f}%, {norm_y * 100:.1f}%"


def _extension_of(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def save_floorplan_image(
    upload: FileStorage | None,
    upload_folder: Path,
    max_bytes: int,
    max_dimension: int,
) -> FloorplanImage:
    """Validate, sanitize and store an uploaded floor-plan image.

    The file is decoded with Pillow and re-encoded, so the stored file is
    always a genuine PNG/JPEG and never a script or an HTML file with an image
    extension.  The original filename is kept only as a display label.
    """
    if upload is None or not upload.filename:
        raise FloorplanError("Choose a PNG, JPG or JPEG image to upload.")

    original_name = Path(upload.filename).name
    extension = _extension_of(original_name)
    if extension not in ALLOWED_EXTENSIONS:
        raise FloorplanError("Floor-plan images must be PNG, JPG or JPEG files.")

    data = upload.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise FloorplanError(
            f"The image is too large. The maximum size is {max_bytes // (1024 * 1024)} MB."
        )
    if not data:
        raise FloorplanError("The uploaded image is empty.")

    # Pillow is imported lazily so the rest of the application can still be
    # imported in environments where image support is being installed.
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:  # pragma: no cover - dependency is in requirements
        raise FloorplanError(
            "Image support is not installed. Run 'pip install -r requirements.txt'."
        ) from exc

    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_PIL_FORMATS:
                raise FloorplanError("Floor-plan images must be PNG, JPG or JPEG files.")
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            has_alpha = image.mode in ("RGBA", "LA") or (
                image.mode == "P" and "transparency" in image.info
            )
            if has_alpha:
                image = image.convert("RGBA")
                output_format, output_extension = "PNG", ".png"
            else:
                image = image.convert("RGB")
                output_format, output_extension = "JPEG", ".jpg"

            if max(image.size) > max_dimension:
                image.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
            width_px, height_px = image.size
            if width_px < 1 or height_px < 1:
                raise FloorplanError("The uploaded image has no usable area.")

            upload_folder.mkdir(parents=True, exist_ok=True)
            filename = f"floorplan-{uuid.uuid4().hex}{output_extension}"
            destination = upload_folder / filename
            save_kwargs = {"quality": 90, "optimize": True} if output_format == "JPEG" else {}
            image.save(destination, format=output_format, **save_kwargs)
    except FloorplanError:
        raise
    except UnidentifiedImageError as exc:
        raise FloorplanError(
            "The selected file is not a readable PNG or JPEG image."
        ) from exc
    except Image.DecompressionBombError as exc:
        raise FloorplanError("The image dimensions are unreasonably large.") from exc
    except (OSError, ValueError) as exc:
        raise FloorplanError(
            "The selected image could not be processed. Try a different file."
        ) from exc

    return FloorplanImage(
        filename=filename,
        original_name=original_name[:255],
        width_px=width_px,
        height_px=height_px,
    )


def discard_floorplan_image(filename: str | None, upload_folder: Path) -> None:
    """Delete a just-uploaded image that no survey ended up using."""
    if filename:
        delete_floorplan_image(filename, upload_folder)


def delete_floorplan_image(filename: str | None, upload_folder: Path) -> bool:
    """Delete a stored floor-plan image, refusing path traversal attempts."""
    if not filename:
        return False
    if Path(filename).name != filename or _extension_of(filename) not in ALLOWED_EXTENSIONS:
        return False
    path = upload_folder / filename
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def floorplan_file_path(filename: str | None, upload_folder: Path) -> Path | None:
    """Resolve a stored filename inside the upload folder, safely."""
    if not filename or Path(filename).name != filename:
        return None
    if _extension_of(filename) not in ALLOWED_EXTENSIONS:
        return None
    return upload_folder / filename


def floorplan_exists(survey: Any, upload_folder: Path) -> bool:
    """True when the survey's floor-plan image is present on disk."""
    path = floorplan_file_path(getattr(survey, "floorplan_image", None), upload_folder)
    return path is not None and path.is_file()
