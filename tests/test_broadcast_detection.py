"""check_if_ip_is_broadcast reads the interfaces through psutil (#1872).

Each fake below has the shape psutil.net_if_addrs() gives on that platform,
from getifaddrs on Linux and macOS and GetAdaptersAddresses on Windows.
"""

import socket
from typing import NamedTuple

import psutil
import pytest

from ledfx.utils import check_if_ip_is_broadcast


class Address(NamedTuple):
    """The fields of psutil's snicaddr."""

    family: int
    address: str
    netmask: str | None
    broadcast: str | None
    ptp: str | None


LINUX = {
    "lo": [
        Address(socket.AF_INET, "127.0.0.1", "255.0.0.0", None, None),
        Address(
            socket.AF_INET6,
            "::1",
            "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
            None,
            None,
        ),
        Address(psutil.AF_LINK, "00:00:00:00:00:00", None, None, None),
    ],
    "eth0": [
        Address(
            socket.AF_INET, "198.51.100.10", "255.255.255.0", "198.51.100.255", None
        ),
        Address(psutil.AF_LINK, "52:54:00:12:34:56", None, "ff:ff:ff:ff:ff:ff", None),
    ],
    # A point-to-point link names its peer, never a broadcast address.
    "tun0": [
        Address(socket.AF_INET, "10.8.0.6", "255.255.255.255", None, "10.8.0.5"),
    ],
}

MACOS = {
    "lo0": [Address(socket.AF_INET, "127.0.0.1", "255.0.0.0", None, None)],
    "en0": [
        Address(psutil.AF_LINK, "a4:83:e7:00:00:01", None, None, None),
        Address(socket.AF_INET, "10.0.0.20", "255.255.0.0", "10.0.255.255", None),
        Address(socket.AF_INET6, "fe80::1%en0", "ffff:ffff:ffff:ffff::", None, None),
    ],
    "utun3": [Address(socket.AF_INET, "100.64.0.2", None, None, "100.64.0.1")],
}

# On Windows psutil 7.2 reports no broadcast address; neither did netifaces2.
WINDOWS = {
    "Ethernet": [
        Address(psutil.AF_LINK, "52-54-00-12-34-56", None, None, None),
        Address(socket.AF_INET, "198.51.100.10", "255.255.255.0", None, None),
    ],
    "Loopback Pseudo-Interface 1": [
        Address(socket.AF_INET, "127.0.0.1", "255.0.0.0", None, None),
    ],
}


@pytest.mark.parametrize(
    ("interfaces", "ip", "is_broadcast"),
    [
        (LINUX, "198.51.100.255", True),
        (LINUX, "198.51.100.10", False),
        (LINUX, "10.8.0.5", False),
        (LINUX, "ff:ff:ff:ff:ff:ff", False),
        (LINUX, "255.255.255.255", False),
        (MACOS, "10.0.255.255", True),
        (MACOS, "198.51.100.255", False),
        (MACOS, "100.64.0.1", False),
        (WINDOWS, "198.51.100.255", False),
        (WINDOWS, "198.51.100.10", False),
    ],
    ids=[
        "linux-broadcast",
        "linux-own-address",
        "linux-ptp-peer",
        "linux-link-broadcast",
        "linux-limited-broadcast",
        "macos-broadcast",
        "macos-other-subnet",
        "macos-ptp-peer",
        "windows-no-broadcast",
        "windows-own-address",
    ],
)
def test_broadcast_detection(
    monkeypatch: pytest.MonkeyPatch,
    interfaces: dict[str, list[Address]],
    ip: str,
    is_broadcast: bool,
) -> None:
    def net_if_addrs() -> dict[str, list[Address]]:
        return interfaces

    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", net_if_addrs)
    assert check_if_ip_is_broadcast(ip) is is_broadcast


def test_an_unreadable_interface_list_is_not_broadcast(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def net_if_addrs() -> dict[str, list[Address]]:
        raise OSError("no interfaces")

    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", net_if_addrs)
    assert check_if_ip_is_broadcast("198.51.100.255") is False
    assert "Unable to check if ip is a broadcast address" in caplog.text
