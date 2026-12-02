"""Server-side heatmap images used by PDF reports.

The interactive heatmap is drawn in the browser, but a report needs a static
image.  Grid cells show measured averages.  On a floor plan, the coloured
surface between measurement points is an inverse-distance-weighted (IDW)
estimate and is labelled as such; the dots are actual measurements.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from models.database import Survey
from services.floorplan import floorplan_file_path
from services.scoring import collect_locations
from services.signal_analyzer import (
    CATEGORY_INFO,
    CATEGORY_ORDER,
    SignalCategory,
    SignalThresholds,
    classify_signal,
)

CELL = 84
GAP = 6
MARGIN_LEFT = 52
MARGIN_TOP = 96
LEGEND_HEIGHT = 110
MAX_IDW_POINTS = 400


def _font(size: int = 14):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - older Pillow
        return ImageFont.load_default()


def _text(draw: ImageDraw.ImageDraw, xy, text, fill="#1f2937", size: int = 14):
    draw.text(xy, str(text), fill=fill, font=_font(size))


def _category_color(category: SignalCategory | None) -> str:
    if category is None:
        return "#e5e7eb"
    return CATEGORY_INFO[category].color


def _legend(draw: ImageDraw.ImageDraw, width: int, top: int, note: str) -> None:
    x = 16
    y = top + 12
    for category in CATEGORY_ORDER:
        info = CATEGORY_INFO[category]
        draw.rectangle((x, y, x + 20, y + 20), fill=info.color, outline="#374151")
        _text(draw, (x + 28, y + 2), info.label, size=13)
        x += 150
    _text(draw, (16, y + 34), note, fill="#4b5563", size=12)
    draw.line((16, top + 4, width - 16, top + 4), fill="#d1d5db", width=1)


def _title(draw: ImageDraw.ImageDraw, survey: Survey, subtitle: str) -> None:
    _text(draw, (16, 14), f"ColdSpot coverage: {survey.name}", size=20)
    _text(
        draw,
        (16, 42),
        f"{survey.building} | {survey.floor_label} | {subtitle}",
        fill="#4b5563",
        size=13,
    )


def _draw_router(draw: ImageDraw.ImageDraw, x: float, y: float) -> None:
    radius = 12
    draw.ellipse(
        (x - radius, y - radius, x + radius, y + radius),
        fill="#1d4ed8",
        outline="#ffffff",
        width=3,
    )
    _text(draw, (x - 8, y - 8), "AP", fill="#ffffff", size=12)


def render_grid_heatmap(
    survey: Survey, thresholds: SignalThresholds
) -> Image.Image:
    from services.coverage import analyze_survey

    analysis = analyze_survey(survey, thresholds)
    width = MARGIN_LEFT + survey.grid_width * (CELL + GAP) - GAP + 20
    height = MARGIN_TOP + survey.grid_height * (CELL + GAP) - GAP + LEGEND_HEIGHT + 20
    image = Image.new("RGB", (max(width, 760), height), "#ffffff")
    draw = ImageDraw.Draw(image)
    _title(
        draw,
        survey,
        f"grid {survey.grid_width} x {survey.grid_height} (cells are measured averages)",
    )

    for x in range(1, survey.grid_width + 1):
        _text(
            draw,
            (MARGIN_LEFT + (x - 1) * (CELL + GAP) + CELL // 2 - 10, MARGIN_TOP - 24),
            f"X{x}",
            size=12,
        )
    for y in range(1, survey.grid_height + 1):
        _text(
            draw,
            (10, MARGIN_TOP + (y - 1) * (CELL + GAP) + CELL // 2 - 8),
            f"Y{y}",
            size=12,
        )

    for cell in analysis.cells.values():
        left = MARGIN_LEFT + (cell.x - 1) * (CELL + GAP)
        top = MARGIN_TOP + (cell.y - 1) * (CELL + GAP)
        color = _category_color(cell.category)
        draw.rectangle((left, top, left + CELL, top + CELL), fill=color, outline="#9ca3af")
        if cell.is_empty:
            _text(draw, (left + CELL // 2 - 6, top + CELL // 2 - 8), "-", size=18)
        else:
            info = CATEGORY_INFO[cell.category]
            text_color = info.text_color
            _text(
                draw,
                (left + 8, top + 12),
                f"{cell.avg_dbm:.1f}",
                fill=text_color,
                size=17,
            )
            _text(
                draw,
                (left + 8, top + CELL - 24),
                f"{cell.count} reading{'s' if cell.count != 1 else ''}",
                fill=text_color,
                size=11,
            )
            if cell.is_dead:
                draw.line(
                    (left + 4, top + 4, left + CELL - 4, top + CELL - 4),
                    fill="#ffffff",
                    width=2,
                )
                draw.line(
                    (left + CELL - 4, top + 4, left + 4, top + CELL - 4),
                    fill="#ffffff",
                    width=2,
                )

    if survey.has_router:
        router_x = MARGIN_LEFT + survey.router_x * (
            survey.grid_width * (CELL + GAP) - GAP
        )
        router_y = MARGIN_TOP + survey.router_y * (
            survey.grid_height * (CELL + GAP) - GAP
        )
        _draw_router(draw, router_x, router_y)

    _legend(
        draw,
        image.width,
        height - LEGEND_HEIGHT,
        "Measured cells only. Empty cells have no measurements. "
        "Blue AP marker = router/access point.",
    )
    return image


def _idw_estimate(nx: float, ny: float, points: list[tuple[float, float, float]]) -> float:
    weighted = 0.0
    total_weight = 0.0
    for px, py, value in points:
        distance_sq = (nx - px) ** 2 + (ny - py) ** 2
        if distance_sq < 1e-10:
            return value
        weight = 1.0 / distance_sq
        weighted += weight * value
        total_weight += weight
    return weighted / total_weight if total_weight else -100.0


def render_floorplan_heatmap(
    survey: Survey,
    thresholds: SignalThresholds,
    upload_folder: Path,
    max_width: int = 1000,
) -> Image.Image | None:
    path = floorplan_file_path(survey.floorplan_image, upload_folder)
    if path is None or not path.exists():
        return None

    with Image.open(path) as source:
        base = source.convert("RGB")
    if base.width > max_width:
        ratio = max_width / base.width
        base = base.resize((max_width, max(1, round(base.height * ratio))), Image.LANCZOS)

    locations = [
        location
        for location in collect_locations(survey.measurements, survey, thresholds)
        if location.norm_x is not None and location.norm_y is not None
    ]
    points = [
        (location.norm_x, location.norm_y, location.avg_dbm) for location in locations
    ]
    if len(points) > MAX_IDW_POINTS:
        step = len(points) / MAX_IDW_POINTS
        points = [points[min(len(points) - 1, int(i * step))] for i in range(MAX_IDW_POINTS)]

    canvas = base.convert("RGBA")
    if points:
        overlay = Image.new("RGBA", canvas.size, (255, 255, 255, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        columns = min(140, max(30, canvas.width // 8))
        rows = max(20, round(columns * canvas.height / canvas.width))
        cell_w = canvas.width / columns
        cell_h = canvas.height / rows
        for row in range(rows):
            for column in range(columns):
                nx = (column + 0.5) / columns
                ny = (row + 0.5) / rows
                estimate = _idw_estimate(nx, ny, points)
                category = classify_signal(estimate, thresholds)
                color = CATEGORY_INFO[category].color.lstrip("#")
                rgb = tuple(int(color[i : i + 2], 16) for i in (0, 2, 4))
                overlay_draw.rectangle(
                    (
                        round(column * cell_w),
                        round(row * cell_h),
                        round((column + 1) * cell_w) + 1,
                        round((row + 1) * cell_h) + 1,
                    ),
                    fill=(*rgb, 105),
                )
        canvas = Image.alpha_composite(canvas, overlay)

    draw = ImageDraw.Draw(canvas)
    for location in locations:
        x = location.norm_x * canvas.width
        y = location.norm_y * canvas.height
        radius = 9
        color = CATEGORY_INFO[location.category].color
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=color,
            outline="#ffffff",
            width=2,
        )
        if location.is_dead:
            draw.line((x - 5, y - 5, x + 5, y + 5), fill="#ffffff", width=2)
            draw.line((x + 5, y - 5, x - 5, y + 5), fill="#ffffff", width=2)

    if survey.has_router:
        _draw_router(
            draw,
            survey.router_x * canvas.width,
            survey.router_y * canvas.height,
        )

    # Add a title band above the image and a legend band below it.
    header_height = 70
    band_height = 92
    result = Image.new(
        "RGB", (canvas.width, canvas.height + header_height + band_height + 46), "#ffffff"
    )
    result.paste(canvas.convert("RGB"), (0, header_height))
    draw = ImageDraw.Draw(result)
    _title(
        draw,
        survey,
        "floor-plan coverage (dots are measured; surface between dots is estimated)",
    )
    _legend(
        draw,
        result.width,
        header_height + canvas.height + 30,
        "Measured points are dots. IDW estimates are shown only between points "
        "and are never stored as measurements. Blue AP marker = router.",
    )
    return result


def render_heatmap_png(
    survey: Survey,
    thresholds: SignalThresholds,
    upload_folder: Path,
) -> bytes:
    """Render the survey's heatmap as PNG bytes for reports."""
    image = None
    if survey.mapping_mode == "floorplan" and survey.has_floorplan:
        image = render_floorplan_heatmap(survey, thresholds, upload_folder)
    if image is None:
        image = render_grid_heatmap(survey, thresholds)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
