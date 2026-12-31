"""check_if_ip_is_broadcast reads the interfaces through psutil (#1872).

Each fake below has the shape psutil.net_if_addrs() gives on that platform,
from getifaddrs on Linux and macOS and GetAdaptersAddresses on Windows.
"""

import socket
from typing import NamedTuple

import psutil
import pytest

from ledfx.utils import check_if_ip_is_broadcast
from tests.test_utilities.logged import logged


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
    # A /30 point-to-point link: its subnet has a broadcast address, the link not.
    "tun1": [
        Address(socket.AF_INET, "10.9.0.6", "255.255.255.252", None, "10.9.0.5"),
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
# check_if_ip_is_broadcast works it out from the address and netmask.
WINDOWS = {
    "Ethernet": [
        Address(psutil.AF_LINK, "52-54-00-12-34-56", None, None, None),
        Address(socket.AF_INET, "198.51.100.10", "255.255.255.0", None, None),
    ],
    "Loopback Pseudo-Interface 1": [
        Address(socket.AF_INET, "127.0.0.1", "255.0.0.0", None, None),
    ],
}


# Interface data that ipaddress cannot read is skipped, not raised.
UNPARSEABLE = {
    "eth0": [Address(socket.AF_INET, "198.51.100.10", "not-a-netmask", None, None)],
}


class FakeInterfaces:
    """Stands in for psutil.net_if_addrs: answers with interfaces, or raises
    error."""

    def __init__(
        self,
        interfaces: dict[str, list[Address]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.interfaces = interfaces or {}
        self.error = error

    def net_if_addrs(self) -> dict[str, list[Address]]:
        if self.error is not None:
            raise self.error
        return self.interfaces


@pytest.mark.parametrize(
    ("interfaces", "ip", "is_broadcast"),
    [
        (LINUX, "198.51.100.255", True),
        (LINUX, "198.51.100.10", False),
        (LINUX, "10.8.0.5", False),
        (LINUX, "ff:ff:ff:ff:ff:ff", False),
        (LINUX, "255.255.255.255", True),
        (MACOS, "10.0.255.255", True),
        (MACOS, "198.51.100.255", False),
        (MACOS, "100.64.0.1", False),
        (LINUX, "10.8.0.6", False),
        (LINUX, "10.9.0.7", False),
        (LINUX, "127.255.255.255", False),
        (WINDOWS, "198.51.100.255", True),
        (WINDOWS, "198.51.100.10", False),
        (WINDOWS, "127.255.255.255", False),
        (UNPARSEABLE, "198.51.100.255", False),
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
        "linux-ptp-own-address",
        "linux-ptp-30",
        "linux-loopback",
        "windows-broadcast",
        "windows-own-address",
        "windows-loopback",
        "unparseable-netmask",
    ],
)
def test_broadcast_detection(
    monkeypatch: pytest.MonkeyPatch,
    interfaces: dict[str, list[Address]],
    ip: str,
    is_broadcast: bool,
) -> None:
    fake = FakeInterfaces(interfaces)
    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", fake.net_if_addrs)
    assert check_if_ip_is_broadcast(ip) is is_broadcast


# OSError from getifaddrs (Linux, macOS); RuntimeError from
# GetAdaptersAddresses (psutil on Windows).
@pytest.mark.parametrize("error", [OSError("no interfaces"), RuntimeError("failed")])
def test_an_unreadable_interface_list_is_not_broadcast(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    fake = FakeInterfaces(error=error)
    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", fake.net_if_addrs)
    assert check_if_ip_is_broadcast("198.51.100.255") is False
    assert len(logged(caplog, "ledfx.utils")) == 1


def test_the_limited_broadcast_address_needs_no_interface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeInterfaces(error=OSError("no interfaces"))
    monkeypatch.setattr("ledfx.utils.psutil.net_if_addrs", fake.net_if_addrs)
    assert check_if_ip_is_broadcast("255.255.255.255") is True
