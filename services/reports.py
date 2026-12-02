"""Survey report generation: CSV, JSON and formatted PDF.

Reports contain only data stored in the database.  Recommendations are
rule-based observations about the measured locations; they never promise a
particular improvement.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Any

from models.database import Measurement, Survey
from services.analytics import build_analytics_payload
from services.floorplan import format_position
from services.heatmap_image import render_heatmap_png
from services.history import signal_statistics
from services.scoring import (
    CoverageScore,
    CoverageScoreConfig,
    LocationSummary,
    compute_coverage_score,
    score_explanation,
)
from services.signal_analyzer import CATEGORY_INFO, SignalThresholds


class ReportError(RuntimeError):
    """Raised when a report cannot be generated."""


def _location_label(measurement: Measurement, survey: Survey) -> str:
    if measurement.has_normalized_position:
        return format_position(
            measurement.norm_x,
            measurement.norm_y,
            survey.floorplan_width_m,
            survey.floorplan_height_m,
        )
    return f"({measurement.x}, {measurement.y})"


def _sorted_measurements(survey: Survey) -> list[Measurement]:
    return sorted(survey.measurements, key=lambda m: (m.timestamp, m.id))


def build_recommendations(
    survey: Survey,
    score: CoverageScore,
    thresholds: SignalThresholds,
) -> list[str]:
    """Generate cautious recommendations from the measured locations."""
    if not score.locations:
        return [
            "No measurements have been recorded. Record readings at several "
            "locations before changing router or access-point placement."
        ]

    recommendations: list[str] = []
    weak_or_dead = [
        location
        for location in score.locations
        if location.is_weak or location.is_dead
    ]
    dead = [location for location in score.locations if location.is_dead]

    if dead:
        worst = min(score.locations, key=lambda location: location.avg_dbm)
        recommendations.append(
            f"Investigate the {len(dead)} dead-zone location"
            f"{'' if len(dead) == 1 else 's'}; the poorest measured location is "
            f"{worst.label} at {worst.avg_dbm:.1f} dBm."
        )
    if len(dead) >= 2 or score.dead_percent >= 20:
        recommendations.append(
            "Consider an additional access point if several areas have poor "
            "coverage. Place it where it can serve the measured weak areas "
            "rather than assuming a single router can cover the whole space."
        )
    if weak_or_dead:
        examples = ", ".join(
            f"{location.label} ({location.avg_dbm:.1f} dBm)"
            for location in sorted(weak_or_dead, key=lambda loc: loc.avg_dbm)[:5]
        )
        recommendations.append(
            f"Investigate locations with consistently weak signal: {examples}. "
            "Walls, distance and interference are possible causes to check."
        )
    if score.average_dbm is not None and score.average_dbm < thresholds.fair_min:
        recommendations.append(
            "The average measured signal is below the Fair threshold. Consider "
            "placing the router closer to the centre of the measured area and "
            "then record the same locations again to compare."
        )
    if survey.has_router and weak_or_dead:
        positioned = [
            location
            for location in weak_or_dead
            if location.norm_x is not None and location.norm_y is not None
        ]
        if positioned:
            centre_x = sum(location.norm_x for location in positioned) / len(positioned)
            centre_y = sum(location.norm_y for location in positioned) / len(positioned)
            distance = (
                (centre_x - survey.router_x) ** 2
                + (centre_y - survey.router_y) ** 2
            ) ** 0.5
            if distance > 0.35:
                recommendations.append(
                    "The router marker is far from the measured weak area "
                    f"(about {distance * 100:.0f}% of the floor-plan diagonal "
                    "away). Consider testing a more central position; this is a "
                    "suggestion to verify, not a guaranteed fix."
                )
    if score.measured_area_percent < 50:
        recommendations.append(
            f"Only {score.measured_area_percent:.1f}% of the reference grid has "
            "measurements. Record more locations before making placement decisions."
        )
    if not weak_or_dead:
        recommendations.append(
            "No weak or dead-zone locations were measured. Continue recording in "
            "unmeasured areas; this result does not guarantee coverage everywhere."
        )
    else:
        recommendations.append(
            "These suggestions are based only on the measurements above. "
            "Treat them as options to test and verify by measuring again; "
            "no improvement is guaranteed."
        )
    return recommendations


def build_report_context(
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig,
    upload_folder: Path,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or datetime.now()
    score = compute_coverage_score(survey, thresholds, config)
    analytics = build_analytics_payload(survey, thresholds, config)
    measurements = _sorted_measurements(survey)
    history_stats = signal_statistics(measurements)
    weak_areas = [
        location
        for location in score.locations
        if location.is_weak or location.is_dead
    ]
    weak_areas.sort(key=lambda location: location.avg_dbm)
    return {
        "survey": survey,
        "generated_at": generated_at,
        "score": score,
        "analytics": analytics,
        "measurements": measurements,
        "history": history_stats,
        "weak_areas": weak_areas,
        "recommendations": build_recommendations(survey, score, thresholds),
        "explanation": score_explanation(score, thresholds),
        "heatmap_png": render_heatmap_png(survey, thresholds, upload_folder),
    }


def measurements_csv(survey: Survey) -> str:
    """CSV export of every measurement in a survey."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "measurement_id",
            "survey_id",
            "survey_name",
            "timestamp",
            "grid_x",
            "grid_y",
            "normalized_x",
            "normalized_y",
            "location",
            "ssid",
            "bssid",
            "signal_dbm",
            "signal_dbm_estimated",
            "signal_percent",
            "channel",
            "frequency_mhz",
            "security",
            "ip_address",
            "gateway",
        ]
    )
    for measurement in _sorted_measurements(survey):
        writer.writerow(
            [
                measurement.id,
                survey.id,
                survey.name,
                measurement.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                measurement.x,
                measurement.y,
                "" if measurement.norm_x is None else f"{measurement.norm_x:.6f}",
                "" if measurement.norm_y is None else f"{measurement.norm_y:.6f}",
                _location_label(measurement, survey),
                measurement.ssid or "",
                measurement.bssid or "",
                f"{measurement.signal_dbm:.1f}",
                "yes" if measurement.signal_dbm_estimated else "no",
                "" if measurement.signal_percent is None else measurement.signal_percent,
                "" if measurement.channel is None else measurement.channel,
                "" if measurement.frequency_mhz is None else measurement.frequency_mhz,
                measurement.security or "",
                measurement.ip_address or "",
                measurement.gateway or "",
            ]
        )
    return output.getvalue()


def report_json(
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """JSON export containing the survey, its score and all measurements."""
    generated_at = generated_at or datetime.now()
    score = compute_coverage_score(survey, thresholds, config)
    measurements = _sorted_measurements(survey)
    return {
        "application": "ColdSpot",
        "report_type": "survey_measurements",
        "generated_at": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "notice": (
            "ColdSpot Coverage Score is an application-defined metric. "
            "Floor-plan heatmaps are based on collected measurements; "
            "interpolated values are not included in this export."
        ),
        "survey": survey.to_dict(),
        "coverage_score": score.to_dict(),
        "statistics": {
            "measurement_count": len(measurements),
            "average_dbm": score.average_dbm,
            "min_dbm": score.min_dbm,
            "max_dbm": score.max_dbm,
            "acceptable_percent": score.acceptable_percent,
            "weak_percent": score.weak_percent,
            "dead_percent": score.dead_percent,
        },
        "measurements": [
            {
                **measurement.to_dict(),
                "location": _location_label(measurement, survey),
            }
            for measurement in measurements
        ],
    }


def render_pdf_report(
    context: dict[str, Any],
    thresholds: SignalThresholds,
) -> bytes:
    """Render a formatted PDF report from :func:`build_report_context`."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import cm
        from reportlab.platypus import (
            Image,
            LongTable,
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError as exc:  # pragma: no cover - dependency in requirements
        raise ReportError(
            "PDF support is not installed. Run 'pip install -r requirements.txt'."
        ) from exc

    survey: Survey = context["survey"]
    score: CoverageScore = context["score"]
    generated_at: datetime = context["generated_at"]
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=1.6 * cm,
        rightMargin=1.6 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm,
        title=f"ColdSpot report - {survey.name}",
        author="ColdSpot",
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=8, leading=10))
    styles.add(
        ParagraphStyle(
            name="ReportTitle", parent=styles["Title"], fontSize=20, spaceAfter=8
        )
    )
    styles.add(
        ParagraphStyle(
            name="Section", parent=styles["Heading2"], fontSize=13, spaceBefore=12, spaceAfter=6
        )
    )
    story: list[Any] = []

    story.append(Paragraph("ColdSpot Survey Report", styles["ReportTitle"]))
    story.append(
        Paragraph(
            f"Generated {generated_at.strftime('%Y-%m-%d %H:%M:%S')} - "
            "Wi-Fi coverage and dead-zone mapping",
            styles["Small"],
        )
    )
    story.append(Spacer(1, 8))

    story.append(Paragraph("1. Survey information", styles["Section"]))
    info_rows = [
        ["Survey name", survey.name],
        ["Building", survey.building],
        ["Floor", survey.floor_label],
        ["Mapping mode", "Floor plan" if survey.mapping_mode == "floorplan" else "Grid"],
        ["Reference grid", f"{survey.grid_width} x {survey.grid_height}"],
        [
            "Floor-plan dimensions",
            (
                f"{survey.floorplan_width_m:g} m x {survey.floorplan_height_m:g} m"
                if survey.floorplan_width_m and survey.floorplan_height_m
                else "Not specified"
            ),
        ],
        ["Survey date", survey.created_at.strftime("%Y-%m-%d")],
        [
            "Wi-Fi network(s)",
            ", ".join(
                sorted(
                    {
                        f"{m.ssid or 'Hidden'} ({m.bssid})" if m.bssid else (m.ssid or "Hidden")
                        for m in context["measurements"]
                    }
                )
            )
            or "No measurements",
        ],
        ["Number of measurements", str(len(context["measurements"]))],
    ]
    info_table = Table(info_rows, colWidths=[4.4 * cm, 12.4 * cm])
    info_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f4f6")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(info_table)

    story.append(Paragraph("2. Coverage summary", styles["Section"]))
    if score.available:
        score_text = f"{score.score:.1f} / 100 ({score.category_label})"
        if score.preliminary:
            score_text += " - preliminary"
    else:
        score_text = "Unavailable"
    summary_rows = [
        ["ColdSpot Coverage Score", score_text],
        ["Average signal", f"{score.average_dbm:.1f} dBm" if score.average_dbm is not None else "-"],
        ["Best signal", f"{score.max_dbm:.1f} dBm" if score.max_dbm is not None else "-"],
        ["Worst signal", f"{score.min_dbm:.1f} dBm" if score.min_dbm is not None else "-"],
        ["Acceptable coverage", f"{score.acceptable_percent:.1f}% of measured locations"],
        ["Weak-signal area", f"{score.weak_percent:.1f}% of measured locations"],
        ["Dead-zone area", f"{score.dead_percent:.1f}% of measured locations"],
        ["Measured locations", f"{score.location_count} ({score.measurement_count} readings)"],
    ]
    summary_table = Table(summary_rows, colWidths=[5.2 * cm, 11.6 * cm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f4f6")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(summary_table)
    if score.reason:
        story.append(Spacer(1, 4))
        story.append(Paragraph(score.reason, styles["Small"]))

    story.append(Paragraph("3. Coverage heatmap", styles["Section"]))
    heatmap_png = context["heatmap_png"]
    try:
        from reportlab.lib.utils import ImageReader

        reader = ImageReader(io.BytesIO(heatmap_png))
        image_width, image_height = reader.getSize()
        display_width = 16.8 * cm
        display_height = display_width * image_height / image_width
        max_height = 15.5 * cm
        if display_height > max_height:
            display_height = max_height
            display_width = display_height * image_width / image_height
        story.append(Image(io.BytesIO(heatmap_png), width=display_width, height=display_height))
    except Exception:
        story.append(Paragraph("The heatmap image could not be embedded.", styles["Small"]))
    story.append(
        Paragraph(
            "Grid cells show measured averages. On floor plans, the coloured "
            "surface between measured points is an inverse-distance-weighted "
            "estimate; measured points are shown as dots. Empty cells have no data.",
            styles["Small"],
        )
    )

    story.append(Paragraph("4. Weak areas", styles["Section"]))
    weak_areas: list[LocationSummary] = context["weak_areas"]
    if weak_areas:
        rows = [["Location", "Average signal", "Category", "Readings"]]
        for location in weak_areas[:40]:
            rows.append(
                [
                    location.label,
                    f"{location.avg_dbm:.1f} dBm",
                    CATEGORY_INFO[location.category].label,
                    str(location.count),
                ]
            )
        table = LongTable(rows, colWidths=[6.2 * cm, 3.6 * cm, 3.6 * cm, 2.4 * cm], repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d1d5db")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(table)
        if len(weak_areas) > 40:
            story.append(
                Paragraph(
                    f"Only the first 40 of {len(weak_areas)} weak/dead locations are shown.",
                    styles["Small"],
                )
            )
    else:
        story.append(Paragraph("No weak-signal or dead-zone locations were measured.", styles["BodyText"]))

    story.append(Paragraph("5. Historical analysis", styles["Section"]))
    history = context["history"]
    if history and history["count"] >= 2:
        history_rows = [
            ["Readings", str(history["count"])],
            ["First reading", history["first_timestamp"].strftime("%Y-%m-%d %H:%M:%S")],
            ["Last reading", history["last_timestamp"].strftime("%Y-%m-%d %H:%M:%S")],
            ["Minimum", f"{history['min_dbm']:.1f} dBm"],
            ["Maximum", f"{history['max_dbm']:.1f} dBm"],
            ["Average", f"{history['avg_dbm']:.1f} dBm"],
            ["Variation (standard deviation)", f"{history['variation_dbm']:.2f} dB"],
            ["Range", f"{history['range_dbm']:.1f} dB"],
        ]
        history_table = Table(history_rows, colWidths=[6.2 * cm, 10.6 * cm])
        history_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f4f6")),
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(history_table)
    else:
        story.append(
            Paragraph(
                "Insufficient historical data: at least two measurements are "
                "needed to describe variation over time.",
                styles["BodyText"],
            )
        )

    story.append(Paragraph("6. Recommendations", styles["Section"]))
    for recommendation in context["recommendations"]:
        story.append(Paragraph(f"• {recommendation}", styles["BodyText"]))
        story.append(Spacer(1, 3))

    story.append(Spacer(1, 10))
    story.append(
        Paragraph(
            "The ColdSpot Coverage Score is an application-defined metric, not an "
            "industry-standard Wi-Fi score. Recommendations are based on the "
            "measurements in this survey and do not guarantee an improvement.",
            styles["Small"],
        )
    )

    def _footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#6b7280"))
        canvas.drawString(
            1.6 * cm,
            0.8 * cm,
            f"ColdSpot | {survey.name} | generated {generated_at.strftime('%Y-%m-%d %H:%M')}",
        )
        canvas.drawRightString(A4[0] - 1.6 * cm, 0.8 * cm, f"Page {doc.page}")
        canvas.restoreState()

    try:
        document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    except Exception as exc:
        raise ReportError(f"The PDF report could not be generated: {exc}") from exc
    return buffer.getvalue()
