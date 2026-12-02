"""Tests for the Wi-Fi scanner service.

The tests feed recorded command output to the parsers, so they run on any
operating system and never touch a real network.
"""

from __future__ import annotations

import subprocess

import pytest

from services import wifi_scanner
from services.wifi_scanner import (
    ErrorCode,
    LinuxWifiScanner,
    MacWifiScanner,
    ScannerError,
    UnsupportedWifiScanner,
    WifiInfo,
    WindowsWifiScanner,
    channel_from_frequency,
    get_wifi_info,
    get_wifi_scanner,
    normalize_bssid,
    parse_airport,
    parse_dbm,
    parse_int,
    parse_ipconfig,
    parse_iw_link,
    parse_netsh_interfaces,
    parse_nmcli_device_status,
    parse_nmcli_wifi_list,
    parse_route_default,
    parse_signal_percent,
    radio_type_from_iw,
    run_command,
    select_connected_interface,
    select_ip_config,
)

# ---------------------------------------------------------------------------
# Sample command output
# ---------------------------------------------------------------------------

NETSH_CONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wireless-AC 9560 160MHz
    GUID                   : 6f1a5c2b-0d2e-4a1b-9c3d-1f2e3d4c5b6a
    Physical address       : a4:c3:f0:12:34:56
    State                  : connected
    SSID                   : CampusNet
    BSSID                  : 00:11:22:33:44:55
    Network type           : Infrastructure
    Radio type             : 802.11ac
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Connection mode        : Auto
    Channel                : 149
    Receive rate (Mbps)    : 780
    Transmit rate (Mbps)   : 866.7
    Signal                 : 72%
    Profile                : CampusNet

    Hosted network status  : Not available
"""

NETSH_TWO_INTERFACES = """
There are 2 interfaces on the system:

    Name                   : Virtual Adapter
    Description            : Microsoft Wi-Fi Direct Virtual Adapter
    State                  : disconnected
    SSID                   :
    BSSID                  :

    Name                   : Wi-Fi
    Description            : Intel(R) Wireless-AC 9560 160MHz
    State                  : connected
    SSID                   : Lab:5G
    BSSID                  : AA-BB-CC-DD-EE-FF
    Radio type             : 802.11ax
    Channel                : 36
    Signal                 : 100%
"""

NETSH_DISCONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wireless-AC 9560 160MHz
    State                  : disconnected
    SSID                   :
    BSSID                  :
    Radio type             : 802.11ac
    Channel                :
    Signal                 :
"""

NETSH_NO_INTERFACE = "There is no wireless interface on the system.\n"

NETSH_NO_SIGNAL = "\n".join(
    line for line in NETSH_CONNECTED.splitlines() if not line.strip().startswith("Signal")
)

IPCONFIG = """
Windows IP Configuration


Wireless LAN adapter Wi-Fi:

   Connection-specific DNS Suffix  . : campus.example
   IPv6 Address. . . . . . . . . . . : fe80::1c2b:3d4e:5f60:7a8b%12
   IPv4 Address. . . . . . . . . . . : 192.168.1.25(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : fe80::1%12
                                        192.168.1.1
   DHCP Server . . . . . . . . . . . : 192.168.1.1

Ethernet adapter Ethernet:

   Media State . . . . . . . . . . . : Media disconnected
   Connection-specific DNS Suffix  . :
"""

IPCONFIG_ETHERNET_ONLY = """
Windows IP Configuration


Ethernet adapter Ethernet:

   IPv4 Address. . . . . . . . . . . : 10.0.0.5(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 10.0.0.1
"""

NMCLI_STATUS = "lo:loopback:unmanaged\nwlan0:wifi:connected\neth0:ethernet:unavailable\n"

NMCLI_WIFI_LIST = (
    "no:Guest:00\\:11\\:22\\:33\\:44\\:66:1:35\n"
    "yes:Campus\\:Net:00\\:11\\:22\\:33\\:44\\:55:149:72\n"
)

IW_LINK = """Connected to 00:11:22:33:44:55 (on wlan0)
\tSSID: Campus:Net
\tfreq: 5745
\tRX: 1234567 bytes (1234 packets)
\tsignal: -55 dBm
\trx bitrate: 866.7 Mbit/s VHT-MCS 9 80MHz short GI VHT-NSS 2
\ttx bitrate: 866.7 Mbit/s VHT-MCS 9 80MHz short GI VHT-NSS 2
"""

AIRPORT = """     agrCtlRSSI: -55
     agrExtRSSI: 0
    agrCtlNoise: -92
          state: running
        op mode: station
     lastTxRate: 600
          BSSID: 00:11:22:33:44:55
           SSID: CampusNet
        channel: 149,80
"""

ROUTE_DEFAULT = """   route to: default
destination: default
       mask: default
    gateway: 192.168.1.1
  interface: en0
"""


def fake_runner(outputs: dict[str, str]):
    """Return a ``run_command`` replacement backed by a dictionary."""

    def _run(args, timeout=None, env=None):
        command = args[0]
        if command not in outputs:
            raise ScannerError(ErrorCode.TOOL_MISSING, f"{command} missing")
        return outputs[command]

    return _run


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def test_parse_signal_percent():
    assert parse_signal_percent("72%") == 72
    assert parse_signal_percent(" 100 % ") == 100
    assert parse_signal_percent("") is None
    assert parse_signal_percent(None) is None
    assert parse_signal_percent("120%") is None


def test_parse_dbm():
    assert parse_dbm("-55 dBm") == -55
    assert parse_dbm("-55.5 dBm") == -55.5
    assert parse_dbm("unknown") is None
    assert parse_dbm("12 dBm") is None  # positive values are not signal levels


def test_parse_int():
    assert parse_int("149") == 149
    assert parse_int("") is None
    assert parse_int(None) is None


def test_normalize_bssid():
    assert normalize_bssid("00:11:22:33:44:55") == "00:11:22:33:44:55"
    assert normalize_bssid("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_bssid("not-a-mac") is None
    assert normalize_bssid(None) is None


# ---------------------------------------------------------------------------
# Windows: netsh
# ---------------------------------------------------------------------------


def test_parse_netsh_interfaces_reads_every_property():
    interfaces = parse_netsh_interfaces(NETSH_CONNECTED)

    assert len(interfaces) == 1
    interface = interfaces[0]
    assert interface["name"] == "Wi-Fi"
    assert interface["state"] == "connected"
    assert interface["ssid"] == "CampusNet"
    assert interface["bssid"] == "00:11:22:33:44:55"
    assert interface["radio type"] == "802.11ac"
    assert interface["channel"] == "149"
    assert interface["signal"] == "72%"
    # The "Hosted network status" line is outside any interface block.
    assert "hosted network status" not in interface


def test_parse_netsh_interfaces_without_wireless_adapter():
    assert parse_netsh_interfaces(NETSH_NO_INTERFACE) == []


def test_select_connected_interface_skips_disconnected_adapters():
    interfaces = parse_netsh_interfaces(NETSH_TWO_INTERFACES)
    selected = select_connected_interface(interfaces)

    assert selected is not None
    assert selected["name"] == "Wi-Fi"
    assert selected["ssid"] == "Lab:5G"


def test_select_connected_interface_returns_none_when_disconnected():
    assert select_connected_interface(parse_netsh_interfaces(NETSH_DISCONNECTED)) is None


def test_parse_ipconfig_reads_address_and_gateway():
    adapters = parse_ipconfig(IPCONFIG)

    wifi = next(
        adapter for adapter in adapters if adapter["__name__"] == "Wireless LAN adapter Wi-Fi"
    )
    assert wifi["ip"] == "192.168.1.25"  # "(Preferred)" is stripped
    assert wifi["gateway"] == "192.168.1.1"  # IPv4 gateway, not the IPv6 one
    assert "ip" not in adapters[-1]  # disconnected Ethernet has no address


def test_select_ip_config_prefers_the_wireless_adapter():
    assert select_ip_config(parse_ipconfig(IPCONFIG)) == ("192.168.1.25", "192.168.1.1")
    assert select_ip_config(parse_ipconfig(IPCONFIG_ETHERNET_ONLY)) == ("10.0.0.5", "10.0.0.1")
    assert select_ip_config([]) == (None, None)


def test_windows_scanner_reads_a_connected_network(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner,
        "run_command",
        fake_runner({"netsh": NETSH_CONNECTED, "ipconfig": IPCONFIG}),
    )

    info = WindowsWifiScanner().scan()

    assert info.can_record
    assert info.error is None
    assert info.ssid == "CampusNet"
    assert info.bssid == "00:11:22:33:44:55"
    assert info.signal_percent == 72
    assert info.signal_dbm == -64.0  # (72 / 2) - 100
    assert info.signal_dbm_estimated is True
    assert info.channel == 149
    assert info.radio_type == "802.11ac"
    assert info.ip_address == "192.168.1.25"
    assert info.gateway == "192.168.1.1"
    assert info.platform_name


def test_windows_scanner_uses_the_connected_interface(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner,
        "run_command",
        fake_runner({"netsh": NETSH_TWO_INTERFACES, "ipconfig": ""}),
    )

    info = WindowsWifiScanner().scan()

    assert info.ssid == "Lab:5G"  # the colon inside the SSID is preserved
    assert info.bssid == "aa:bb:cc:dd:ee:ff"
    assert info.signal_dbm == -50.0
    assert info.ip_address is None


def test_windows_scanner_reports_a_disconnected_adapter(monkeypatch):
    monkeypatch.setattr(wifi_scanner, "run_command", fake_runner({"netsh": NETSH_DISCONNECTED}))

    info = WindowsWifiScanner().scan()

    assert info.error_code == ErrorCode.NOT_CONNECTED
    assert "not connected" in info.error
    assert info.connected is False
    assert not info.can_record
    assert info.signal_dbm is None


def test_windows_scanner_reports_a_missing_adapter(monkeypatch):
    monkeypatch.setattr(wifi_scanner, "run_command", fake_runner({"netsh": NETSH_NO_INTERFACE}))

    info = WindowsWifiScanner().scan()

    assert info.error_code == ErrorCode.NO_WIRELESS_INTERFACE
    assert not info.can_record


def test_windows_scanner_reports_a_missing_signal(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner,
        "run_command",
        fake_runner({"netsh": NETSH_NO_SIGNAL, "ipconfig": IPCONFIG}),
    )

    info = WindowsWifiScanner().scan()

    assert info.error_code == ErrorCode.MISSING_SIGNAL
    assert info.connected is True
    assert info.signal_dbm is None
    assert not info.can_record


def test_windows_scanner_survives_a_failing_ipconfig(monkeypatch):
    monkeypatch.setattr(wifi_scanner, "run_command", fake_runner({"netsh": NETSH_CONNECTED}))

    info = WindowsWifiScanner().scan()

    assert info.can_record  # the signal reading is still usable
    assert info.ip_address is None
    assert info.gateway is None


def test_windows_scanner_reports_a_missing_netsh(monkeypatch):
    def _missing(*_args, **_kwargs):
        raise ScannerError(ErrorCode.TOOL_MISSING, "netsh was not found")

    monkeypatch.setattr(wifi_scanner, "run_command", _missing)

    info = WindowsWifiScanner().scan()

    assert info.error_code == ErrorCode.TOOL_MISSING
    assert info.error == "netsh was not found"


# ---------------------------------------------------------------------------
# Running commands
# ---------------------------------------------------------------------------


class CompletedProcess:
    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_run_command_returns_decoded_output(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(stdout=b"SSID : CampusNet"),
    )
    assert run_command(["netsh"]) == "SSID : CampusNet"


def test_run_command_tolerates_undecodable_bytes(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(stdout=b"\xff\xfeSSID : CampusNet"),
    )
    assert "SSID : CampusNet" in run_command(["netsh"])


def test_run_command_reports_a_missing_program(monkeypatch):
    def _raise(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(wifi_scanner.subprocess, "run", _raise)

    with pytest.raises(ScannerError) as excinfo:
        run_command(["netsh"])
    assert excinfo.value.code == ErrorCode.TOOL_MISSING


def test_run_command_reports_a_timeout(monkeypatch):
    def _raise(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="netsh", timeout=5)

    monkeypatch.setattr(wifi_scanner.subprocess, "run", _raise)

    with pytest.raises(ScannerError) as excinfo:
        run_command(["netsh"], timeout=5)
    assert excinfo.value.code == ErrorCode.COMMAND_FAILED
    assert "did not respond" in excinfo.value.message


def test_run_command_reports_a_non_zero_exit_code(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(
            stderr=b"The service is not running.", returncode=1
        ),
    )

    with pytest.raises(ScannerError) as excinfo:
        run_command(["netsh"])
    assert excinfo.value.code == ErrorCode.COMMAND_FAILED
    assert "The service is not running." in excinfo.value.message


# ---------------------------------------------------------------------------
# Linux and macOS helpers
# ---------------------------------------------------------------------------


def test_parse_nmcli_device_status():
    devices = parse_nmcli_device_status(NMCLI_STATUS)
    assert {"device": "wlan0", "type": "wifi", "state": "connected"} in devices


def test_parse_nmcli_wifi_list_handles_escaped_colons():
    networks = parse_nmcli_wifi_list(NMCLI_WIFI_LIST)
    active = next(network for network in networks if network["active"] == "yes")

    assert active["ssid"] == "Campus:Net"
    assert active["bssid"] == "00:11:22:33:44:55"
    assert active["channel"] == "149"
    assert active["signal"] == "72"


def test_parse_iw_link():
    link = parse_iw_link(IW_LINK)

    assert link["connected to"] == "00:11:22:33:44:55"
    assert link["ssid"] == "Campus:Net"
    assert link["freq"] == "5745"
    assert parse_dbm(link["signal"]) == -55


def test_parse_iw_link_when_not_connected():
    assert parse_iw_link("Not connected.") == {}


def test_channel_from_frequency():
    assert channel_from_frequency(2412) == 1
    assert channel_from_frequency(2437) == 6
    assert channel_from_frequency(2484) == 14
    assert channel_from_frequency(5745) == 149
    assert channel_from_frequency(None) is None


def test_radio_type_from_iw():
    assert radio_type_from_iw("866.7 Mbit/s VHT-MCS 9 80MHz", 5745) == "802.11ac"
    assert radio_type_from_iw("286.7 Mbit/s HE-MCS 7 80MHz", 5745) == "802.11ax"
    assert radio_type_from_iw("72.2 Mbit/s MCS 7 short GI", 2412) == "802.11n"
    assert radio_type_from_iw("", 2412) == "2.4 GHz band"
    assert radio_type_from_iw(None, None) is None


def test_linux_scanner_uses_measured_dbm_when_iw_is_available(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner,
        "run_command",
        fake_runner(
            {
                "nmcli": NMCLI_STATUS + "\n" + NMCLI_WIFI_LIST,
                "iw": IW_LINK,
                "ip": "2: wlan0    inet 192.168.1.25/24 brd 192.168.1.255 scope global wlan0",
            }
        ),
    )

    info = LinuxWifiScanner().scan()

    assert info.can_record
    assert info.ssid == "Campus:Net"
    assert info.signal_dbm == -55
    assert info.signal_dbm_estimated is False  # measured by iw
    assert info.signal_percent == 72  # measured by nmcli
    assert info.signal_percent_estimated is False
    assert info.channel == 149
    assert info.radio_type == "802.11ac"
    assert info.ip_address == "192.168.1.25"


def test_linux_scanner_estimates_dbm_without_iw(monkeypatch):
    def _run(args, timeout=None, env=None):
        if args[0] == "nmcli" and args[-1] == "status":
            return NMCLI_STATUS
        if args[0] == "nmcli":
            return NMCLI_WIFI_LIST
        raise ScannerError(ErrorCode.TOOL_MISSING, f"{args[0]} missing")

    monkeypatch.setattr(wifi_scanner, "run_command", _run)

    info = LinuxWifiScanner().scan()

    assert info.can_record
    assert info.signal_dbm == -64.0
    assert info.signal_dbm_estimated is True
    assert info.ip_address is None


def test_linux_scanner_reports_no_wireless_device(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner, "run_command", fake_runner({"nmcli": "lo:loopback:unmanaged\n"})
    )

    info = LinuxWifiScanner().scan()

    assert info.error_code == ErrorCode.NO_WIRELESS_INTERFACE


def test_linux_scanner_explains_a_missing_nmcli(monkeypatch):
    monkeypatch.setattr(wifi_scanner, "run_command", fake_runner({}))

    info = LinuxWifiScanner().scan()

    assert info.error_code == ErrorCode.TOOL_MISSING
    assert "nmcli" in info.error
    assert not info.can_record


def test_parse_airport_and_route():
    details = parse_airport(AIRPORT)
    assert details["state"] == "running"
    assert details["ssid"] == "CampusNet"
    assert details["channel"] == "149,80"

    gateway, interface = parse_route_default(ROUTE_DEFAULT)
    assert (gateway, interface) == ("192.168.1.1", "en0")


def test_mac_scanner_reads_a_connected_network(monkeypatch):
    monkeypatch.setattr(
        wifi_scanner,
        "run_command",
        fake_runner(
            {
                wifi_scanner.AIRPORT_PATH: AIRPORT,
                "route": ROUTE_DEFAULT,
                "ipconfig": "192.168.1.25\n",
            }
        ),
    )

    info = MacWifiScanner().scan()

    assert info.can_record
    assert info.ssid == "CampusNet"
    assert info.signal_dbm == -55
    assert info.signal_dbm_estimated is False
    assert info.signal_percent == 90  # derived from dBm
    assert info.signal_percent_estimated is True
    assert info.channel == 149
    assert info.ip_address == "192.168.1.25"
    assert info.gateway == "192.168.1.1"


def test_mac_scanner_explains_a_missing_airport(monkeypatch):
    monkeypatch.setattr(wifi_scanner, "run_command", fake_runner({}))

    info = MacWifiScanner().scan()

    assert info.error_code == ErrorCode.TOOL_MISSING
    assert "airport" in info.error
    assert not info.can_record


# ---------------------------------------------------------------------------
# Platform selection and safety net
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "system_name, expected",
    [
        ("Windows", WindowsWifiScanner),
        ("Linux", LinuxWifiScanner),
        ("Darwin", MacWifiScanner),
        ("FreeBSD", UnsupportedWifiScanner),
    ],
)
def test_scanner_selection(monkeypatch, system_name, expected):
    monkeypatch.setattr(wifi_scanner.platform, "system", lambda: system_name)
    assert isinstance(get_wifi_scanner(), expected)


def test_unsupported_operating_system_is_reported_clearly():
    info = UnsupportedWifiScanner("FreeBSD").scan()

    assert info.error_code == ErrorCode.UNSUPPORTED_OS
    assert "FreeBSD" in info.error
    assert not info.can_record


def test_get_wifi_info_never_raises(monkeypatch):
    def _explode(*_args, **_kwargs):
        raise RuntimeError("driver crashed")

    monkeypatch.setattr(wifi_scanner, "get_wifi_scanner", _explode)

    info = get_wifi_info()

    assert isinstance(info, WifiInfo)
    assert info.error_code == ErrorCode.UNEXPECTED
    assert "driver crashed" in info.error


# ---------------------------------------------------------------------------
# Presentation helpers
# ---------------------------------------------------------------------------


def test_display_fields_mark_measured_estimated_and_unavailable_values():
    info = WifiInfo(
        available=True,
        connected=True,
        source="netsh wlan show interfaces",
        platform_name="Windows",
        ssid="CampusNet",
        signal_percent=72,
        signal_dbm=-64.0,
        signal_dbm_estimated=True,
        channel=149,
    )
    fields = {field["key"]: field for field in info.display_fields()}

    assert fields["ssid"]["source"] == "measured"
    assert fields["signal_percent"]["value"] == "72%"
    assert fields["signal_percent"]["source"] == "measured"
    assert fields["signal_dbm"]["value"] == "-64 dBm"
    assert fields["signal_dbm"]["source"] == "estimated"
    assert fields["bssid"]["value"] == wifi_scanner.NOT_AVAILABLE
    assert fields["bssid"]["source"] == "unavailable"
    assert fields["timestamp"]["source"] == "measured"


def test_measured_dbm_is_not_labelled_as_estimated():
    info = WifiInfo(
        available=True, connected=True, signal_dbm=-55.0, signal_dbm_estimated=False
    )
    fields = {field["key"]: field for field in info.display_fields()}
    assert fields["signal_dbm"]["source"] == "measured"


def test_to_dict_contains_the_raw_values():
    info = WifiInfo(available=True, connected=True, ssid="CampusNet", signal_dbm=-64.0)
    data = info.to_dict()

    assert data["ssid"] == "CampusNet"
    assert data["signal_dbm"] == -64.0
    assert data["can_record"] is True
    assert len(data["fields"]) == 9


# ---------------------------------------------------------------------------
# Phase 2: nearby-network parsing for the comparison page
# ---------------------------------------------------------------------------


def test_parse_nmcli_wifi_list_reads_every_column():
    output = (
        "yes:CampusNet:AA\\:BB\\:CC\\:00\\:00\\:01:36:5180 MHz:82:WPA2\n"
        "no:Lab\\:Guest:AA\\:BB\\:CC\\:00\\:00\\:02:6:2437 MHz:61:WPA2\n"
    )
    networks = parse_nmcli_wifi_list(output)

    assert len(networks) == 2
    assert networks[0] == {
        "active": "yes",
        "ssid": "CampusNet",
        "bssid": "AA:BB:CC:00:00:01",
        "channel": "36",
        "frequency": "5180 MHz",
        "signal": "82",
        "security": "WPA2",
    }
    # Escaped colons inside the SSID are restored and do not shift the columns.
    assert networks[1]["ssid"] == "Lab:Guest"
    assert networks[1]["signal"] == "61"


def test_parse_nmcli_wifi_list_supports_the_five_column_form():
    networks = parse_nmcli_wifi_list("no:Cafe:11\\:22\\:33\\:44\\:55\\:66:11:54\n")
    assert networks == [
        {
            "active": "no",
            "ssid": "Cafe",
            "bssid": "11:22:33:44:55:66",
            "channel": "11",
            "signal": "54",
        }
    ]


def test_parse_nmcli_wifi_list_skips_malformed_rows():
    assert parse_nmcli_wifi_list("too:few\n\n") == []
