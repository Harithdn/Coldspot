"""Wi-Fi information reader.

ColdSpot only *reads* information about the network the computer is already
connected to.  It never searches for other networks, never probes other
devices and never handles Wi-Fi passwords.

Back ends
---------
Windows  ``netsh wlan show interfaces`` + ``ipconfig`` (the primary target).
Linux    ``nmcli`` for the connection details, ``iw`` for a measured dBm
         value and ``ip`` for the address/gateway.
macOS    ``airport -I`` + ``route``/``ipconfig`` (best effort).

:func:`get_wifi_info` never raises: every problem is reported through the
``error`` / ``error_code`` fields of the returned :class:`WifiInfo`.
"""

from __future__ import annotations

import locale
import logging
import os
import platform
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services.signal_analyzer import dbm_to_percent, percent_to_dbm

logger = logging.getLogger(__name__)

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
NOT_AVAILABLE = "Not available"
DEFAULT_TIMEOUT = 5.0


class ErrorCode:
    """Stable identifiers for the reasons a reading can fail."""

    UNSUPPORTED_OS = "unsupported_os"
    NO_WIRELESS_INTERFACE = "no_wireless_interface"
    NOT_CONNECTED = "not_connected"
    TOOL_MISSING = "tool_missing"
    COMMAND_FAILED = "command_failed"
    MISSING_SIGNAL = "missing_signal"
    UNEXPECTED = "unexpected_error"


class ScannerError(Exception):
    """A Wi-Fi command could not be run or did not return usable output."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------


@dataclass
class WifiInfo:
    """One reading of the computer's current Wi-Fi connection.

    ``available`` means a wireless interface was found and could be read.
    ``connected`` means that interface is associated with a network.
    ``error`` is set whenever the reading cannot be used to record a
    measurement (not connected, no signal, command failure, ...).
    """

    available: bool = False
    connected: bool = False
    error: str | None = None
    error_code: str | None = None
    platform_name: str = ""
    source: str = ""
    ssid: str | None = None
    bssid: str | None = None
    signal_percent: int | None = None
    signal_percent_estimated: bool = False
    signal_dbm: float | None = None
    signal_dbm_estimated: bool = True
    channel: int | None = None
    frequency_mhz: int | None = None
    security: str | None = None
    radio_type: str | None = None
    ip_address: str | None = None
    gateway: str | None = None
    timestamp: datetime = field(default_factory=datetime.now)

    @property
    def can_record(self) -> bool:
        """True when this reading may be stored as a measurement."""
        return (
            self.error is None
            and self.available
            and self.connected
            and self.signal_dbm is not None
        )

    def with_error(self, error: ScannerError) -> WifiInfo:
        self.error = error.message
        self.error_code = error.code
        return self

    def display_fields(self) -> list[dict[str, str]]:
        """Rows for the user interface, each tagged measured/estimated."""

        def row(key: str, label: str, value: Any, estimated: bool = False) -> dict[str, str]:
            if value is None or value == "":
                return {"key": key, "label": label, "value": NOT_AVAILABLE, "source": "unavailable"}
            return {
                "key": key,
                "label": label,
                "value": str(value),
                "source": "estimated" if estimated else "measured",
            }

        rows = [
            row("ssid", "SSID", self.ssid),
            row("bssid", "BSSID", self.bssid),
            row(
                "signal_percent",
                "Signal percentage",
                f"{self.signal_percent}%" if self.signal_percent is not None else None,
                estimated=self.signal_percent_estimated,
            ),
            row(
                "signal_dbm",
                "Signal strength",
                f"{self.signal_dbm:.0f} dBm" if self.signal_dbm is not None else None,
                estimated=self.signal_dbm_estimated,
            ),
            row("channel", "Channel", self.channel),
        ]
        # Frequency and security are shown when the OS provides them.  They
        # are omitted otherwise so the Phase 1 field list stays unchanged.
        if self.frequency_mhz is not None:
            rows.append(row("frequency", "Frequency", f"{self.frequency_mhz} MHz"))
        if self.security:
            rows.append(row("security", "Security", self.security))
        rows.extend(
            [
                row("radio_type", "Radio type", self.radio_type),
                row("ip_address", "IP address", self.ip_address),
                row("gateway", "Default gateway", self.gateway),
                row("timestamp", "Read at", self.timestamp.strftime(TIMESTAMP_FORMAT)),
            ]
        )
        return rows

    def to_dict(self) -> dict[str, Any]:
        """Plain dictionary (handy for logging and tests)."""
        return {
            "available": self.available,
            "connected": self.connected,
            "can_record": self.can_record,
            "error": self.error,
            "error_code": self.error_code,
            "platform": self.platform_name,
            "source": self.source,
            "ssid": self.ssid,
            "bssid": self.bssid,
            "signal_percent": self.signal_percent,
            "signal_percent_estimated": self.signal_percent_estimated,
            "signal_dbm": self.signal_dbm,
            "signal_dbm_estimated": self.signal_dbm_estimated,
            "channel": self.channel,
            "frequency_mhz": self.frequency_mhz,
            "security": self.security,
            "radio_type": self.radio_type,
            "ip_address": self.ip_address,
            "gateway": self.gateway,
            "timestamp": self.timestamp.strftime(TIMESTAMP_FORMAT),
            "fields": self.display_fields(),
        }


@dataclass(frozen=True)
class NearbyNetwork:
    """One network reported by the operating system's Wi-Fi scan list.

    ColdSpot only reads the list the OS already exposes; it never sends probe
    requests itself and never handles passwords.
    """

    ssid: str | None = None
    bssid: str | None = None
    signal_percent: int | None = None
    signal_dbm: float | None = None
    signal_dbm_estimated: bool = True
    channel: int | None = None
    frequency_mhz: int | None = None
    security: str | None = None
    radio_type: str | None = None
    source: str = ""

    @property
    def identity_key(self) -> str:
        if self.bssid:
            return f"bssid:{self.bssid.lower()}"
        return f"ssid:{self.ssid or ''}"

    @property
    def label(self) -> str:
        return self.ssid or "Hidden network"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ssid": self.ssid,
            "bssid": self.bssid,
            "signal_percent": self.signal_percent,
            "signal_dbm": self.signal_dbm,
            "signal_dbm_estimated": self.signal_dbm_estimated,
            "channel": self.channel,
            "frequency_mhz": self.frequency_mhz,
            "security": self.security,
            "radio_type": self.radio_type,
            "source": self.source,
            "identity_key": self.identity_key,
            "label": self.label,
        }


@dataclass
class NetworkScanResult:
    """Result of reading the OS's nearby-network list (never raises)."""

    networks: list[NearbyNetwork] = field(default_factory=list)
    error: str | None = None
    error_code: str | None = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "networks": [network.to_dict() for network in self.networks],
            "error": self.error,
            "error_code": self.error_code,
            "source": self.source,
        }


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------

_MAC_RE = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")
_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def parse_int(raw: Any) -> int | None:
    """Return an integer, or ``None`` when the text is not a whole number."""
    if raw is None:
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def parse_signal_percent(raw: Any) -> int | None:
    """Read a signal percentage such as ``"72%"`` or ``"72"`` (or ``None``)."""
    if raw is None:
        return None
    match = re.search(r"(\d{1,3})\s*%?", str(raw))
    if not match:
        return None
    value = int(match.group(1))
    return value if 0 <= value <= 100 else None


def parse_dbm(raw: Any) -> float | None:
    """Read a value such as ``"-55 dBm"`` and return ``-55.0`` (or ``None``)."""
    if raw is None:
        return None
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*dBm", str(raw), re.IGNORECASE)
    if not match:
        return None
    value = float(match.group(1))
    return value if -200.0 <= value <= 0.0 else None


def parse_dbm_value(raw: Any) -> float | None:
    """Read a bare number such as ``"-55"`` as a dBm value (or ``None``)."""
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if -200.0 <= value <= 0.0 else None


def normalize_bssid(raw: Any) -> str | None:
    """Return a lower-case ``aa:bb:cc:dd:ee:ff`` address, or ``None``."""
    if raw is None:
        return None
    candidate = str(raw).strip().lower().replace("-", ":")
    return candidate if _MAC_RE.match(candidate) else None


# ---------------------------------------------------------------------------
# Running system commands
# ---------------------------------------------------------------------------


def _decode(data: bytes | None) -> str:
    """Decode command output, tolerating the Windows console code pages."""
    if not data:
        return ""
    for encoding in (locale.getpreferredencoding(False), "utf-8", "cp1252"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _subprocess_options() -> dict[str, Any]:
    """Hide the console window that Windows would otherwise flash up."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def run_command(
    args: Sequence[str], timeout: float = DEFAULT_TIMEOUT, env: dict[str, str] | None = None
) -> str:
    """Run a fixed system command and return its output.

    Raises :class:`ScannerError` when the command is missing, times out, or
    reports a failure.  ``args`` is always a list of literals defined in this
    module, never user input.
    """
    command = args[0]
    try:
        completed = subprocess.run(
            list(args),
            capture_output=True,
            timeout=timeout,
            env=env,
            **_subprocess_options(),
        )
    except FileNotFoundError as exc:
        raise ScannerError(
            ErrorCode.TOOL_MISSING,
            f"The system command '{command}' was not found on this computer.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ScannerError(
            ErrorCode.COMMAND_FAILED,
            f"The system command '{command}' did not respond within {timeout:g} seconds.",
        ) from exc
    except OSError as exc:
        raise ScannerError(
            ErrorCode.COMMAND_FAILED,
            f"The system command '{command}' could not be started: {exc}",
        ) from exc

    stdout = _decode(completed.stdout)
    stderr = _decode(completed.stderr)
    if completed.returncode != 0:
        detail = next(
            (line.strip() for line in (stderr or stdout).splitlines() if line.strip()),
            f"exit code {completed.returncode}",
        )
        raise ScannerError(
            ErrorCode.COMMAND_FAILED, f"The system command '{command}' failed: {detail}"
        )
    return stdout


# ---------------------------------------------------------------------------
# Scanner base class
# ---------------------------------------------------------------------------


class WifiScanner:
    """Common behaviour for the platform specific scanners."""

    source = "system command"

    def __init__(self, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.timeout = timeout

    def _new_info(self) -> WifiInfo:
        return WifiInfo(platform_name=platform.system(), source=self.source)

    def scan(self) -> WifiInfo:  # pragma: no cover - implemented by subclasses
        raise NotImplementedError

    def scan_networks(self) -> NetworkScanResult:
        """Read the OS's nearby-network list, when the platform supports it."""
        return NetworkScanResult(
            error="Reading nearby Wi-Fi networks is not supported on this system.",
            error_code=ErrorCode.UNSUPPORTED_OS,
            source=self.source,
        )


# ---------------------------------------------------------------------------
# Windows: netsh wlan show interfaces + ipconfig
# ---------------------------------------------------------------------------

#: ``netsh`` prints one line per property.  Keys are compared in lower case.
#: On a non-English Windows these labels are translated; add the labels for
#: your language here if the parser cannot find the values.
NETSH_LABELS = {
    "state": "state",
    "ssid": "ssid",
    "bssid": "bssid",
    "signal": "signal",
    "channel": "channel",
    "radio_type": "radio type",
    "authentication": "authentication",
}


def parse_netsh_interfaces(output: str) -> list[dict[str, str]]:
    """Parse ``netsh wlan show interfaces`` into one dictionary per interface.

    Every interface block starts with a ``Name : ...`` line.  Keys are stored
    in lower case, so ``"Radio type"`` becomes ``"radio type"``.
    """
    interfaces: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            # A blank line ends the block; this keeps the trailing
            # "Hosted network status" line out of the interface details.
            current = None
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "name":
            current = {"name": value}
            interfaces.append(current)
        elif current is not None and key:
            current[key] = value
    return interfaces


def parse_netsh_networks(output: str) -> list[dict[str, str]]:
    """Parse ``netsh wlan show networks mode=bssid``.

    Each BSSID becomes one dictionary with its SSID, authentication, signal,
    channel and radio type.  Windows may show several BSSIDs for one SSID.
    """
    networks: list[dict[str, str]] = []
    current_ssid: str | None = None
    current_auth: str | None = None
    current: dict[str, str] | None = None

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key.startswith("ssid"):
            current_ssid = value or None
            current_auth = None
            current = None
        elif key == "authentication":
            current_auth = value or None
        elif key.startswith("bssid"):
            current = {
                "ssid": current_ssid or "",
                "authentication": current_auth or "",
                "bssid": value,
            }
            networks.append(current)
        elif current is not None and key in ("signal", "radio type", "channel"):
            current[key] = value
    return networks


def select_connected_interface(interfaces: Iterable[dict[str, str]]) -> dict[str, str] | None:
    """Return the first interface whose state is ``connected``."""
    for interface in interfaces:
        if interface.get(NETSH_LABELS["state"], "").strip().lower() == "connected":
            return interface
    return None


def parse_ipconfig(output: str) -> list[dict[str, str]]:
    """Parse ``ipconfig`` into one dictionary per network adapter.

    Each dictionary may contain ``__name__`` (the adapter heading), ``ip``
    (the IPv4 address) and ``gateway`` (the IPv4 default gateway).  Windows
    sometimes prints the IPv4 gateway on the line below the IPv6 one, so a
    continuation line after "Default Gateway" is read as well.
    """
    adapters: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    after_gateway_line = False

    for raw_line in output.splitlines():
        if not raw_line.strip():
            continue
        if not raw_line[0].isspace() and raw_line.rstrip().endswith(":"):
            current = {"__name__": raw_line.strip().rstrip(":")}
            adapters.append(current)
            after_gateway_line = False
            continue
        if current is None:
            continue

        if ":" not in raw_line:
            # Continuation line, e.g. the IPv4 gateway under the IPv6 one.
            match = _IPV4_RE.search(raw_line)
            if after_gateway_line and match:
                current.setdefault("gateway", match.group(1))
                after_gateway_line = False
            continue

        key, _, value = raw_line.partition(":")
        key = key.strip().rstrip(".").strip().lower()
        after_gateway_line = "default gateway" in key
        match = _IPV4_RE.search(value)
        if not match:
            continue
        if "ipv4 address" in key or key == "ip address":
            current.setdefault("ip", match.group(1))
        elif after_gateway_line:
            current.setdefault("gateway", match.group(1))
    return adapters


def select_ip_config(adapters: Iterable[dict[str, str]]) -> tuple[str | None, str | None]:
    """Pick the wireless adapter when possible, else any adapter with an IP."""
    candidates = [adapter for adapter in adapters if adapter.get("ip")]
    if not candidates:
        return None, None

    def is_wireless(adapter: dict[str, str]) -> bool:
        name = adapter.get("__name__", "").lower()
        return any(word in name for word in ("wireless", "wi-fi", "wlan"))

    # Stable sort: wireless adapters first, then the ones that have a gateway.
    candidates.sort(key=lambda adapter: (not is_wireless(adapter), "gateway" not in adapter))
    best = candidates[0]
    return best.get("ip"), best.get("gateway")


class WindowsWifiScanner(WifiScanner):
    """Reads the current connection with ``netsh wlan show interfaces``."""

    source = "netsh wlan show interfaces"

    def scan(self) -> WifiInfo:
        info = self._new_info()
        try:
            output = run_command(["netsh", "wlan", "show", "interfaces"], self.timeout)
        except ScannerError as exc:
            return info.with_error(exc)

        interfaces = parse_netsh_interfaces(output)
        if not interfaces:
            return info.with_error(
                ScannerError(
                    ErrorCode.NO_WIRELESS_INTERFACE,
                    "No wireless network adapter was found on this computer.",
                )
            )

        interface = select_connected_interface(interfaces)
        if interface is None:
            state = interfaces[0].get(NETSH_LABELS["state"], "unknown")
            return info.with_error(
                ScannerError(
                    ErrorCode.NOT_CONNECTED,
                    f"Wi-Fi is not connected (interface state: {state}). "
                    "Connect to a Wi-Fi network and try again.",
                )
            )

        info.available = True
        info.connected = True
        info.ssid = interface.get(NETSH_LABELS["ssid"]) or None
        info.bssid = normalize_bssid(interface.get(NETSH_LABELS["bssid"]))
        info.channel = parse_int(interface.get(NETSH_LABELS["channel"]))
        info.frequency_mhz = channel_to_frequency(info.channel)
        info.security = interface.get(NETSH_LABELS["authentication"]) or None
        info.radio_type = interface.get(NETSH_LABELS["radio_type"]) or None
        info.signal_percent = parse_signal_percent(interface.get(NETSH_LABELS["signal"]))

        if info.signal_percent is not None:
            # Windows only reports a percentage, so the dBm value is estimated.
            info.signal_dbm = percent_to_dbm(info.signal_percent)
            info.signal_dbm_estimated = True
        else:
            info.with_error(
                ScannerError(
                    ErrorCode.MISSING_SIGNAL,
                    "Connected to Wi-Fi, but the system did not report a signal "
                    "strength, so no measurement can be recorded.",
                )
            )

        info.ip_address, info.gateway = self._read_ip_config()
        return info

    def scan_networks(self) -> NetworkScanResult:
        """Read the cached list of visible networks from ``netsh``.

        ``netsh wlan show networks`` does not start a new scan; it reports
        what the Windows wireless service already knows about.
        """
        try:
            output = run_command(
                ["netsh", "wlan", "show", "networks", "mode=bssid"], self.timeout
            )
        except ScannerError as exc:
            return NetworkScanResult(
                error=exc.message, error_code=exc.code, source=self.source
            )

        networks: list[NearbyNetwork] = []
        for entry in parse_netsh_networks(output):
            signal_percent = parse_signal_percent(entry.get("signal"))
            channel = parse_int(entry.get("channel"))
            networks.append(
                NearbyNetwork(
                    ssid=entry.get("ssid") or None,
                    bssid=normalize_bssid(entry.get("bssid")),
                    signal_percent=signal_percent,
                    signal_dbm=(
                        percent_to_dbm(signal_percent)
                        if signal_percent is not None
                        else None
                    ),
                    signal_dbm_estimated=True,
                    channel=channel,
                    frequency_mhz=channel_to_frequency(channel),
                    security=entry.get("authentication") or None,
                    radio_type=entry.get("radio type") or None,
                    source=self.source,
                )
            )
        return NetworkScanResult(networks=networks, source=self.source)

    def _read_ip_config(self) -> tuple[str | None, str | None]:
        """``netsh`` does not show addresses, so ask ``ipconfig`` for them."""
        try:
            output = run_command(["ipconfig"], self.timeout)
        except ScannerError as exc:
            logger.warning("Could not read IP configuration: %s", exc.message)
            return None, None
        return select_ip_config(parse_ipconfig(output))


# ---------------------------------------------------------------------------
# Linux: nmcli (+ iw for a measured dBm value)
# ---------------------------------------------------------------------------

_NMCLI_ENV = {**os.environ, "LC_ALL": "C"}  # keeps nmcli's yes/no in English


def _split_nmcli_row(line: str) -> list[str]:
    """Split a terse nmcli row on unescaped colons and undo the escaping."""
    parts = re.split(r"(?<!\\):", line)
    return [part.replace("\\:", ":").replace("\\\\", "\\") for part in parts]


def parse_nmcli_device_status(output: str) -> list[dict[str, str]]:
    """Parse ``nmcli -t -f DEVICE,TYPE,STATE device status``."""
    devices = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = _split_nmcli_row(line)
        if len(parts) >= 3:
            devices.append({"device": parts[0], "type": parts[1], "state": parts[2]})
    return devices


def parse_nmcli_wifi_list(output: str) -> list[dict[str, str]]:
    """Parse ``nmcli -t -f ACTIVE,SSID,BSSID,CHAN,FREQ,SIGNAL,SECURITY wifi list``.

    With five columns (``ACTIVE,SSID,BSSID,CHAN,SIGNAL``) the signal is the
    last field.  With the seven-column form the fields are
    ``active, ssid, bssid, channel, frequency, signal, security``.
    """
    networks = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = _split_nmcli_row(line)
        if len(parts) >= 7:
            network = {
                "active": parts[0],
                "ssid": parts[1],
                "bssid": parts[2],
                "channel": parts[3],
                "frequency": parts[4],
                "signal": parts[5],
                "security": parts[6],
            }
        elif len(parts) >= 5:
            network = {
                "active": parts[0],
                "ssid": parts[1],
                "bssid": parts[2],
                "channel": parts[3],
                "signal": parts[4],
            }
        else:
            continue
        networks.append(network)
    return networks


def parse_iw_link(output: str) -> dict[str, str]:
    """Parse ``iw dev <device> link`` into a lower-case key/value dictionary.

    The first line looks like ``Connected to 00:11:22:33:44:55 (on wlan0)``
    and is stored under the key ``connected to``.
    """
    result: dict[str, str] = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        connected = re.match(
            r"connected to\s+((?:[0-9a-f]{2}:){5}[0-9a-f]{2})", line, re.IGNORECASE
        )
        if connected:
            result["connected to"] = connected.group(1)
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        result[key.strip().lower()] = value.strip()
    return result


def radio_type_from_iw(bitrate: str | None, frequency_mhz: int | None) -> str | None:
    """Best-effort radio type from the ``iw`` bitrate line.

    ``iw`` names the modulation in the receive bitrate line, for example
    ``"866.7 Mbit/s VHT-MCS 9 80MHz"``: VHT is 802.11ac, HE is 802.11ax and
    HT is 802.11n.  When nothing is recognised the frequency band is reported
    instead, which is honest about what is known.
    """
    text = (bitrate or "").upper()
    if "HE-" in text or "HE " in text:
        return "802.11ax"
    if "VHT-" in text or "VHT " in text:
        return "802.11ac"
    if "HT-" in text or "HT " in text or "MCS" in text:
        return "802.11n"
    if frequency_mhz:
        if frequency_mhz >= 5925:
            return "6 GHz band"
        if frequency_mhz >= 4900:
            return "5 GHz band"
        if frequency_mhz >= 2400:
            return "2.4 GHz band"
    return None


def channel_from_frequency(frequency_mhz: int | None) -> int | None:
    """Convert a Wi-Fi frequency in MHz to its channel number."""
    if not frequency_mhz:
        return None
    if 2412 <= frequency_mhz <= 2472:
        return (frequency_mhz - 2412) // 5 + 1
    if frequency_mhz == 2484:
        return 14
    if 5000 <= frequency_mhz <= 5900:
        return (frequency_mhz - 5000) // 5
    if 5925 <= frequency_mhz <= 7125:
        return (frequency_mhz - 5925) // 5 + 1
    return None


def channel_to_frequency(channel: int | None, band: str | None = None) -> int | None:
    """Best-effort channel -> MHz conversion.

    ``band`` may be ``"2.4"``, ``"5"`` or ``"6"`` when the operating system
    tells us which band a channel belongs to.  Without it the common 2.4 GHz
    and 5 GHz ranges are used; ambiguous 6 GHz channels are not guessed.
    """
    if not channel or channel < 1:
        return None
    band = (band or "").strip().lower()
    if band.startswith("6"):
        return 5950 + 5 * channel if channel <= 233 else None
    if band.startswith("5"):
        return 5000 + 5 * channel if channel <= 196 else None
    if band.startswith("2"):
        if channel <= 13:
            return 2412 + 5 * (channel - 1)
        return 2484 if channel == 14 else None
    if channel == 14:
        return 2484
    if 1 <= channel <= 13:
        return 2412 + 5 * (channel - 1)
    if 36 <= channel <= 196:
        return 5000 + 5 * channel
    return None


def parse_frequency_mhz(raw: Any) -> int | None:
    """Read ``"5180 MHz"`` or ``"5180"`` as an integer frequency."""
    if raw is None:
        return None
    match = re.search(r"(\d{4,5})", str(raw))
    if not match:
        return None
    value = int(match.group(1))
    return value if 2400 <= value <= 7200 else None


class LinuxWifiScanner(WifiScanner):
    """Reads the current connection with NetworkManager's ``nmcli``."""

    source = "nmcli"

    def scan(self) -> WifiInfo:
        info = self._new_info()
        try:
            status = run_command(
                ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status"],
                self.timeout,
                env=_NMCLI_ENV,
            )
        except ScannerError as exc:
            if exc.code == ErrorCode.TOOL_MISSING:
                exc = ScannerError(
                    ErrorCode.TOOL_MISSING,
                    "Wi-Fi information cannot be read because 'nmcli' (NetworkManager) "
                    "was not found on this computer.",
                )
            return info.with_error(exc)

        devices = parse_nmcli_device_status(status)
        wifi_devices = [device for device in devices if device["type"] == "wifi"]
        if not wifi_devices:
            return info.with_error(
                ScannerError(
                    ErrorCode.NO_WIRELESS_INTERFACE,
                    "No wireless network adapter was found on this computer.",
                )
            )
        connected = next((d for d in wifi_devices if d["state"] == "connected"), None)
        if connected is None:
            return info.with_error(
                ScannerError(
                    ErrorCode.NOT_CONNECTED,
                    "Wi-Fi is not connected. Connect to a Wi-Fi network and try again.",
                )
            )

        info.available = True
        info.connected = True
        device_name = connected["device"]

        try:
            listing = run_command(
                [
                    "nmcli", "-t", "-f",
                    "ACTIVE,SSID,BSSID,CHAN,FREQ,SIGNAL,SECURITY",
                    "device", "wifi", "list", "--rescan", "no",
                ],
                self.timeout,
                env=_NMCLI_ENV,
            )
            active = next(
                (n for n in parse_nmcli_wifi_list(listing) if n["active"].lower() == "yes"),
                None,
            )
        except ScannerError as exc:
            logger.warning("Could not list Wi-Fi networks: %s", exc.message)
            active = None

        if active:
            info.ssid = active["ssid"] or None
            info.bssid = normalize_bssid(active["bssid"])
            info.channel = parse_int(active["channel"])
            info.frequency_mhz = parse_frequency_mhz(active.get("frequency"))
            info.security = active.get("security") or None
            info.signal_percent = parse_signal_percent(active["signal"])
            if info.frequency_mhz is None:
                info.frequency_mhz = channel_to_frequency(info.channel)

        self._add_iw_details(info, device_name)

        if info.signal_dbm is None and info.signal_percent is not None:
            info.signal_dbm = percent_to_dbm(info.signal_percent)
            info.signal_dbm_estimated = True
        if info.signal_dbm is not None and info.signal_percent is None:
            info.signal_percent = dbm_to_percent(info.signal_dbm)
            info.signal_percent_estimated = True

        if info.signal_dbm is None:
            info.with_error(
                ScannerError(
                    ErrorCode.MISSING_SIGNAL,
                    "Connected to Wi-Fi, but the system did not report a signal "
                    "strength, so no measurement can be recorded.",
                )
            )

        info.ip_address, info.gateway = self._read_ip_config(device_name)
        return info

    def _add_iw_details(self, info: WifiInfo, device_name: str) -> None:
        """``iw`` reports the real RSSI in dBm; use it when it is installed."""
        try:
            output = run_command(["iw", "dev", device_name, "link"], self.timeout)
        except ScannerError as exc:
            logger.info("iw is unavailable, falling back to nmcli: %s", exc.message)
            return

        link = parse_iw_link(output)
        if "connected to" not in link:
            return

        measured_dbm = parse_dbm(link.get("signal"))
        if measured_dbm is not None:
            info.signal_dbm = measured_dbm
            info.signal_dbm_estimated = False
        info.ssid = info.ssid or link.get("ssid") or None
        info.bssid = info.bssid or normalize_bssid(link.get("connected to"))
        frequency = parse_int(link.get("freq"))
        info.channel = info.channel or channel_from_frequency(frequency)
        info.radio_type = radio_type_from_iw(link.get("rx bitrate"), frequency)

    def _read_ip_config(self, device_name: str) -> tuple[str | None, str | None]:
        ip_address = None
        gateway = None
        try:
            addresses = run_command(
                ["ip", "-4", "-o", "addr", "show", "dev", device_name], self.timeout
            )
            match = re.search(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})", addresses)
            ip_address = match.group(1) if match else None
        except ScannerError as exc:
            logger.info("Could not read the IP address: %s", exc.message)
        try:
            routes = run_command(["ip", "route", "show", "default"], self.timeout)
            match = re.search(r"\bdefault\s+via\s+(\d{1,3}(?:\.\d{1,3}){3})", routes)
            gateway = match.group(1) if match else None
        except ScannerError as exc:
            logger.info("Could not read the default gateway: %s", exc.message)
        return ip_address, gateway

    def scan_networks(self) -> NetworkScanResult:
        """Read NetworkManager's cached Wi-Fi list without forcing a rescan."""
        try:
            output = run_command(
                [
                    "nmcli", "-t", "-f",
                    "ACTIVE,SSID,BSSID,CHAN,FREQ,SIGNAL,SECURITY",
                    "device", "wifi", "list", "--rescan", "no",
                ],
                self.timeout,
                env=_NMCLI_ENV,
            )
        except ScannerError as exc:
            return NetworkScanResult(
                error=exc.message, error_code=exc.code, source=self.source
            )

        networks: list[NearbyNetwork] = []
        for entry in parse_nmcli_wifi_list(output):
            signal_percent = parse_signal_percent(entry.get("signal"))
            channel = parse_int(entry.get("channel"))
            frequency = parse_frequency_mhz(entry.get("frequency"))
            networks.append(
                NearbyNetwork(
                    ssid=entry.get("ssid") or None,
                    bssid=normalize_bssid(entry.get("bssid")),
                    signal_percent=signal_percent,
                    signal_dbm=(
                        percent_to_dbm(signal_percent)
                        if signal_percent is not None
                        else None
                    ),
                    signal_dbm_estimated=True,
                    channel=channel,
                    frequency_mhz=frequency or channel_to_frequency(channel),
                    security=entry.get("security") or None,
                    source=self.source,
                )
            )
        return NetworkScanResult(networks=networks, source=self.source)


# ---------------------------------------------------------------------------
# macOS: airport -I (best effort)
# ---------------------------------------------------------------------------

AIRPORT_PATH = (
    "/System/Library/PrivateFrameworks/Apple80211.framework/"
    "Versions/Current/Resources/airport"
)


def parse_airport(output: str) -> dict[str, str]:
    """Parse ``airport -I`` into a lower-case key/value dictionary."""
    result: dict[str, str] = {}
    for raw_line in output.splitlines():
        if ":" not in raw_line:
            continue
        key, _, value = raw_line.partition(":")
        result[key.strip().lower()] = value.strip()
    return result


_AIRPORT_SCAN_RE = re.compile(
    r"^(.*?)\s+((?:[0-9a-f]{2}:){5}[0-9a-f]{2})\s+(-?\d+)\s+(\S+)\s*(.*)$",
    re.IGNORECASE,
)


def parse_airport_scan(output: str) -> list[dict[str, str]]:
    """Best-effort parser for ``airport -s`` scan output."""
    networks: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.upper().startswith("SSID "):
            continue
        match = _AIRPORT_SCAN_RE.match(line)
        if not match:
            continue
        ssid, bssid, rssi, channel, rest = match.groups()
        parts = rest.split()
        security = " ".join(parts[2:]) if len(parts) > 2 else (parts[0] if parts else "")
        networks.append(
            {
                "ssid": ssid.strip(),
                "bssid": bssid,
                "rssi": rssi,
                "channel": channel.split(",")[0],
                "security": security,
            }
        )
    return networks


def parse_route_default(output: str) -> tuple[str | None, str | None]:
    """Return ``(gateway, interface)`` from ``route -n get default``."""
    gateway = None
    interface = None
    for raw_line in output.splitlines():
        key, _, value = raw_line.strip().partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "gateway":
            gateway = value or None
        elif key == "interface":
            interface = value or None
    return gateway, interface


class MacWifiScanner(WifiScanner):
    """Reads the current connection with macOS's ``airport`` utility."""

    source = "airport -I"

    def _airport_output(self) -> str:
        try:
            return run_command([AIRPORT_PATH, "-I"], self.timeout)
        except ScannerError as exc:
            if exc.code != ErrorCode.TOOL_MISSING:
                raise
            return run_command(["airport", "-I"], self.timeout)

    def _airport_scan_output(self) -> str:
        try:
            return run_command([AIRPORT_PATH, "-s"], self.timeout)
        except ScannerError as exc:
            if exc.code != ErrorCode.TOOL_MISSING:
                raise
            return run_command(["airport", "-s"], self.timeout)

    def scan_networks(self) -> NetworkScanResult:
        """Read the macOS airport scan list (best effort)."""
        try:
            output = self._airport_scan_output()
        except ScannerError as exc:
            return NetworkScanResult(
                error=exc.message, error_code=exc.code, source=self.source
            )

        networks: list[NearbyNetwork] = []
        for entry in parse_airport_scan(output):
            channel = parse_int(entry.get("channel"))
            measured_dbm = parse_dbm_value(entry.get("rssi"))
            networks.append(
                NearbyNetwork(
                    ssid=entry.get("ssid") or None,
                    bssid=normalize_bssid(entry.get("bssid")),
                    signal_percent=(
                        dbm_to_percent(measured_dbm) if measured_dbm is not None else None
                    ),
                    signal_dbm=measured_dbm,
                    signal_dbm_estimated=False,
                    channel=channel,
                    frequency_mhz=channel_to_frequency(channel),
                    security=entry.get("security") or None,
                    source=self.source,
                )
            )
        return NetworkScanResult(networks=networks, source=self.source)

    def scan(self) -> WifiInfo:
        info = self._new_info()
        try:
            output = self._airport_output()
        except ScannerError as exc:
            if exc.code == ErrorCode.TOOL_MISSING:
                exc = ScannerError(
                    ErrorCode.TOOL_MISSING,
                    "The macOS 'airport' utility is not available on this system, "
                    "so Wi-Fi information cannot be read.",
                )
            return info.with_error(exc)

        details = parse_airport(output)
        if details.get("state", "").lower() != "running":
            return info.with_error(
                ScannerError(
                    ErrorCode.NOT_CONNECTED,
                    "Wi-Fi is not connected. Connect to a Wi-Fi network and try again.",
                )
            )

        info.available = True
        info.connected = True
        info.ssid = details.get("ssid") or None
        info.bssid = normalize_bssid(details.get("bssid"))
        info.channel = parse_int(details.get("channel", "").split(",")[0])
        info.frequency_mhz = channel_to_frequency(info.channel)
        info.security = details.get("privacy") or None
        info.signal_dbm = parse_dbm_value(details.get("agrctlrssi"))
        info.signal_dbm_estimated = False
        if info.signal_dbm is not None:
            info.signal_percent = dbm_to_percent(info.signal_dbm)
            info.signal_percent_estimated = True
        else:
            info.with_error(
                ScannerError(
                    ErrorCode.MISSING_SIGNAL,
                    "Connected to Wi-Fi, but the system did not report a signal "
                    "strength, so no measurement can be recorded.",
                )
            )

        info.ip_address, info.gateway = self._read_ip_config()
        return info

    def _read_ip_config(self) -> tuple[str | None, str | None]:
        try:
            route = run_command(["route", "-n", "get", "default"], self.timeout)
        except ScannerError as exc:
            logger.info("Could not read the default route: %s", exc.message)
            return None, None
        gateway, interface = parse_route_default(route)
        ip_address = None
        if interface:
            try:
                ip_address = (
                    run_command(["ipconfig", "getifaddr", interface], self.timeout).strip() or None
                )
            except ScannerError as exc:
                logger.info("Could not read the IP address: %s", exc.message)
        return ip_address, gateway


# ---------------------------------------------------------------------------
# Unsupported platforms and the public entry point
# ---------------------------------------------------------------------------


class UnsupportedWifiScanner(WifiScanner):
    """Used on operating systems without a reader implementation."""

    source = "not supported"

    def __init__(self, system_name: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        super().__init__(timeout)
        self.system_name = system_name

    def scan(self) -> WifiInfo:
        info = self._new_info()
        info.platform_name = self.system_name
        return info.with_error(
            ScannerError(
                ErrorCode.UNSUPPORTED_OS,
                f"Reading Wi-Fi information is not supported on {self.system_name}. "
                "ColdSpot supports Windows (netsh), Linux (nmcli) and macOS (airport).",
            )
        )


def get_wifi_scanner(timeout: float = DEFAULT_TIMEOUT) -> WifiScanner:
    """Return the scanner for the operating system ColdSpot is running on."""
    system_name = platform.system()
    if system_name == "Windows":
        return WindowsWifiScanner(timeout)
    if system_name == "Linux":
        return LinuxWifiScanner(timeout)
    if system_name == "Darwin":
        return MacWifiScanner(timeout)
    return UnsupportedWifiScanner(system_name, timeout)


def get_wifi_info(timeout: float = DEFAULT_TIMEOUT) -> WifiInfo:
    """Read the current Wi-Fi connection.  This function never raises."""
    try:
        return get_wifi_scanner(timeout).scan()
    except Exception as exc:  # last line of defence: the app must not crash
        logger.exception("Unexpected error while reading Wi-Fi information")
        info = WifiInfo(platform_name=platform.system(), source="system command")
        return info.with_error(
            ScannerError(
                ErrorCode.UNEXPECTED,
                f"An unexpected error occurred while reading Wi-Fi information: {exc}",
            )
        )


def get_nearby_networks(timeout: float = DEFAULT_TIMEOUT) -> NetworkScanResult:
    """Read the OS's nearby-network list.  This function never raises."""
    try:
        return get_wifi_scanner(timeout).scan_networks()
    except Exception as exc:  # last line of defence: the app must not crash
        logger.exception("Unexpected error while listing nearby Wi-Fi networks")
        return NetworkScanResult(
            error=f"An unexpected error occurred while listing Wi-Fi networks: {exc}",
            error_code=ErrorCode.UNEXPECTED,
        )
