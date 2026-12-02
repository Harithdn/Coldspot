"""Multiple Wi-Fi network comparison.

Networks are distinguished by BSSID (access point) whenever the operating
system provides it.  Two networks with the same SSID are *not* assumed to be
the same access point.  When only an SSID is available, the comparison is
labelled as SSID-level and that limitation is shown to the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import Any, Iterable

from models.database import Measurement, Survey
from services.scoring import (
    CoverageScore,
    CoverageScoreConfig,
    LocationSummary,
    collect_locations,
    compute_coverage_score,
)
from services.signal_analyzer import SignalCategory, SignalThresholds
from services.wifi_scanner import NearbyNetwork, WifiInfo, normalize_bssid


@dataclass(frozen=True)
class NetworkIdentity:
    """Stable identity for a network/access point."""

    key: str
    ssid: str | None
    bssid: str | None

    @property
    def label(self) -> str:
        return self.ssid or "Hidden network"

    @property
    def is_access_point_specific(self) -> bool:
        return self.bssid is not None

    @property
    def description(self) -> str:
        if self.bssid:
            return f"{self.label} · {self.bssid}"
        if self.ssid:
            return f"{self.label} · BSSID unavailable (SSID-level comparison)"
        return "Unknown network"


def identity_from_values(ssid: str | None, bssid: str | None) -> NetworkIdentity:
    normalized = normalize_bssid(bssid)
    if normalized:
        return NetworkIdentity(
            key=f"bssid:{normalized}", ssid=ssid or None, bssid=normalized
        )
    if ssid:
        return NetworkIdentity(key=f"ssid:{ssid}", ssid=ssid, bssid=None)
    return NetworkIdentity(key="unknown", ssid=None, bssid=None)


def identity_for_measurement(measurement: Measurement) -> NetworkIdentity:
    return identity_from_values(measurement.ssid, measurement.bssid)


def identity_for_nearby(network: NearbyNetwork) -> NetworkIdentity:
    return identity_from_values(network.ssid, network.bssid)


def identity_for_wifi(wifi: WifiInfo) -> NetworkIdentity:
    return identity_from_values(wifi.ssid, wifi.bssid)


@dataclass(frozen=True)
class NetworkSummary:
    """Coverage statistics for one network within one survey."""

    identity: NetworkIdentity
    measurement_count: int
    location_count: int
    average_dbm: float | None
    best_dbm: float | None
    worst_dbm: float | None
    weak_locations: int
    dead_locations: int
    acceptable_percent: float
    dead_percent: float
    channels: tuple[int, ...]
    security: tuple[str, ...]
    score: CoverageScore
    locations: tuple[LocationSummary, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.identity.key,
            "label": self.identity.label,
            "description": self.identity.description,
            "ssid": self.identity.ssid,
            "bssid": self.identity.bssid,
            "access_point_specific": self.identity.is_access_point_specific,
            "measurement_count": self.measurement_count,
            "location_count": self.location_count,
            "average_dbm": self.average_dbm,
            "best_dbm": self.best_dbm,
            "worst_dbm": self.worst_dbm,
            "weak_locations": self.weak_locations,
            "dead_locations": self.dead_locations,
            "acceptable_percent": self.acceptable_percent,
            "dead_percent": self.dead_percent,
            "channels": list(self.channels),
            "security": list(self.security),
            "score": self.score.to_dict(),
        }


def group_measurements(
    measurements: Iterable[Measurement],
) -> dict[str, tuple[NetworkIdentity, list[Measurement]]]:
    groups: dict[str, tuple[NetworkIdentity, list[Measurement]]] = {}
    for measurement in measurements:
        identity = identity_for_measurement(measurement)
        if identity.key not in groups:
            groups[identity.key] = (identity, [])
        groups[identity.key][1].append(measurement)
    return groups


def summarize_network(
    identity: NetworkIdentity,
    measurements: Iterable[Measurement],
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig,
) -> NetworkSummary:
    items = list(measurements)
    readings = [float(measurement.signal_dbm) for measurement in items]
    locations = collect_locations(items, survey, thresholds)
    weak = sum(1 for location in locations if location.is_weak)
    dead = sum(1 for location in locations if location.is_dead)
    acceptable = sum(1 for location in locations if location.is_acceptable)
    channels = tuple(sorted({m.channel for m in items if m.channel is not None}))
    security = tuple(sorted({m.security for m in items if m.security}))
    score = compute_coverage_score(
        survey, thresholds, config, measurements=items
    )
    return NetworkSummary(
        identity=identity,
        measurement_count=len(items),
        location_count=len(locations),
        average_dbm=round(mean(readings), 1) if readings else None,
        best_dbm=max(readings) if readings else None,
        worst_dbm=min(readings) if readings else None,
        weak_locations=weak,
        dead_locations=dead,
        acceptable_percent=(
            round(acceptable / len(locations) * 100.0, 1) if locations else 0.0
        ),
        dead_percent=round(dead / len(locations) * 100.0, 1) if locations else 0.0,
        channels=channels,
        security=security,
        score=score,
        locations=tuple(locations),
    )


def survey_network_summaries(
    survey: Survey,
    thresholds: SignalThresholds,
    config: CoverageScoreConfig,
) -> list[NetworkSummary]:
    groups = group_measurements(survey.measurements)
    summaries = [
        summarize_network(identity, items, survey, thresholds, config)
        for identity, items in groups.values()
    ]
    summaries.sort(key=lambda summary: (-summary.measurement_count, summary.identity.key))
    return summaries


def find_summary(summaries: Iterable[NetworkSummary], key: str | None) -> NetworkSummary | None:
    if not key:
        return None
    return next((summary for summary in summaries if summary.identity.key == key), None)


def _location_map(summary: NetworkSummary) -> dict[str, LocationSummary]:
    return {location.key: location for location in summary.locations}


def compare_network_summaries(
    first: NetworkSummary | None,
    second: NetworkSummary | None,
    survey: Survey,
) -> dict[str, Any]:
    """Compare two networks, preferring measurements at the same locations."""
    if first is None or second is None:
        return {
            "available": False,
            "reason": "Select two networks that both have recorded measurements.",
            "common_locations": [],
            "matched": [],
            "location_overlap": "none",
            "comparable": False,
            "notes": [],
        }

    first_locations = _location_map(first)
    second_locations = _location_map(second)
    common_keys = sorted(set(first_locations) & set(second_locations))
    only_first = set(first_locations) - set(second_locations)
    only_second = set(second_locations) - set(first_locations)

    matched = []
    for key in common_keys:
        a = first_locations[key]
        b = second_locations[key]
        matched.append(
            {
                "key": key,
                "label": a.label,
                "first_dbm": a.avg_dbm,
                "second_dbm": b.avg_dbm,
                "difference_dbm": round(a.avg_dbm - b.avg_dbm, 1),
                "first_category": a.category.value,
                "second_category": b.category.value,
            }
        )

    if not common_keys:
        overlap = "none"
    elif not only_first and not only_second:
        overlap = "same"
    else:
        overlap = "partial"

    notes: list[str] = []
    if not first.identity.is_access_point_specific or not second.identity.is_access_point_specific:
        notes.append(
            "At least one network has no BSSID, so it is identified by SSID only. "
            "Networks with similar SSIDs are not assumed to be the same access point."
        )
    if overlap == "none":
        notes.append(
            "The two networks were measured at different locations, so a "
            "like-for-like comparison is not available."
        )
    elif overlap == "partial":
        notes.append(
            "The networks share some, but not all, measurement locations. "
            "Overall figures describe each network's own coverage."
        )
    if first.measurement_count < 3 or second.measurement_count < 3:
        notes.append("At least one network has very few measurements; treat the comparison as preliminary.")

    first_wins = sum(1 for item in matched if item["difference_dbm"] > 0)
    second_wins = sum(1 for item in matched if item["difference_dbm"] < 0)
    average_difference = (
        round(mean(item["difference_dbm"] for item in matched), 1) if matched else None
    )

    return {
        "available": True,
        "reason": None,
        "common_locations": common_keys,
        "matched": matched,
        "location_overlap": overlap,
        "comparable": overlap in ("same", "partial"),
        "first_only_locations": len(only_first),
        "second_only_locations": len(only_second),
        "first_better_locations": first_wins,
        "second_better_locations": second_wins,
        "average_difference_dbm": average_difference,
        "notes": notes,
        "chart": {
            "labels": ["Average", "Best", "Worst", "Acceptable %", "Coverage score"],
            "first": [
                first.average_dbm,
                first.best_dbm,
                first.worst_dbm,
                first.acceptable_percent,
                first.score.score,
            ],
            "second": [
                second.average_dbm,
                second.best_dbm,
                second.worst_dbm,
                second.acceptable_percent,
                second.score.score,
            ],
            "matched_labels": [item["label"] for item in matched],
            "matched_first": [item["first_dbm"] for item in matched],
            "matched_second": [item["second_dbm"] for item in matched],
        },
    }


def target_matches_wifi(
    wifi: WifiInfo, target_ssid: str | None, target_bssid: str | None
) -> tuple[bool, str | None]:
    """Check that the live connection is the network the user selected.

    ColdSpot never changes networks itself.  Recording a measurement for a
    different network would make the comparison meaningless, so the server
    verifies the current connection first.
    """
    target_bssid = normalize_bssid(target_bssid)
    if target_bssid:
        if not wifi.bssid:
            return False, (
                "The selected network is identified by BSSID, but this computer "
                "did not report a BSSID. Connect to the selected network and try again."
            )
        if wifi.bssid.lower() != target_bssid:
            return False, (
                f"This computer is connected to {wifi.bssid}, not the selected "
                f"access point {target_bssid}. Connect to the selected network first."
            )
        return True, None

    if target_ssid:
        if not wifi.ssid:
            return False, (
                "The selected network has an SSID, but this computer did not report one."
            )
        if wifi.ssid != target_ssid:
            return False, (
                f"This computer is connected to '{wifi.ssid}', not '{target_ssid}'. "
                "Connect to the selected network first."
            )
        return True, None

    return True, None


def category_for_signal(value: float | None) -> SignalCategory | None:
    if value is None:
        return None
    from services.signal_analyzer import DEFAULT_THRESHOLDS, classify_signal

    return classify_signal(value, DEFAULT_THRESHOLDS)
