"""Live API tests must not send device packets to the internet (#2036).

The test definitions create real devices, and an active device sends its
frames to the address it was given. Every address there must be one that
never routes to a real host: loopback, private or TEST-NET.
"""

import ipaddress
from collections.abc import Iterator, Mapping, Sequence

import pytest

from tests.test_definitions.coexistance import coexistance_tests
from tests.test_definitions.devices import device_tests
from tests.test_definitions.lifx import lifx_tests
from tests.test_utilities.test_utils import APITestCase

DEFINITIONS: dict[str, dict[str, APITestCase]] = {
    "coexistance": coexistance_tests,
    "devices": device_tests,
    "lifx": lifx_tests,
}


def ip_addresses(value: object) -> Iterator[str]:
    """Every "ip_address" string in a payload (APITestCase.payload_to_send),
    however deeply nested."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "ip_address" and isinstance(item, str):
                yield item
            else:
                yield from ip_addresses(item)
    elif isinstance(value, Sequence) and not isinstance(value, str):
        for item in value:
            yield from ip_addresses(item)


def device_addresses() -> list[tuple[str, str]]:
    found = []
    for module, cases in DEFINITIONS.items():
        for name, case in cases.items():
            for address in ip_addresses(case.payload_to_send):
                found.append((f"{module}.{name}", address))
    return found


def test_the_definitions_create_devices_with_addresses() -> None:
    # Guards the check below against finding nothing to check.
    assert len(device_addresses()) > 10


@pytest.mark.parametrize(("case", "address"), device_addresses())
def test_device_addresses_never_reach_the_internet(case: str, address: str) -> None:
    assert not ipaddress.ip_address(address).is_global, f"{case} sends to {address}"
