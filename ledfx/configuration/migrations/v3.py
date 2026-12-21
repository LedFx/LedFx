"""schema_version 2 -> 3: E1.31 devices say how they transmit.

E1.31 used to take the keyword "multicast" in ip_address. Its config now
has transmission ("unicast" or "multicast"), and ip_address is the
unicast address only.

The step is idempotent: an entry that has a transmission is already in
the new format, and is left alone. That matters for a file with no
schema_version, which counts as the oldest schema and runs every step.
The exception is unicast with a multicast address, which no device loads
with: an older LedFx, which keeps a transmission it finds, wrote that
address after it.
"""

import ipaddress
import logging

_LOGGER = logging.getLogger(__name__)


# sACN's per-universe multicast groups.
SACN_GROUPS = ipaddress.IPv4Network("239.255.0.0/16")


def is_sacn_group_literal(address: str) -> bool:
    """Whether address is one of sACN's multicast groups (239.255.x.y)."""
    try:
        return ipaddress.IPv4Address(address) in SACN_GROUPS
    except ValueError:
        return False


def e131_config_with_transmission(config: dict[str, object]) -> dict[str, object]:
    """config with transmission set from its ip_address: multicast, with
    the address removed, for the keyword or one of sACN's groups;
    unicast, with the address kept, for anything else. That includes a
    fixed multicast group outside sACN's: the device loads, but unicast
    no longer sends to a group. A config that has a transmission is
    returned as it is, unless it is unicast to a multicast address."""
    if config.get("transmission", "unicast") != "unicast":
        return config
    address = config.get("ip_address")
    if isinstance(address, str):
        address = address.strip()
    if isinstance(address, str) and address.lower() == "multicast":
        multicast = True
    elif isinstance(address, str) and is_sacn_group_literal(address):
        # Unicast refuses an sACN group, so the device would not load.
        _LOGGER.info(
            "E1.31 device %s sent to the multicast address %s: it now uses "
            "multicast, which sends each universe to its own sACN group",
            config.get("name"),
            address,
        )
        multicast = True
    else:
        multicast = False
    if multicast:
        kept = {key: value for key, value in config.items() if key != "ip_address"}
        return {**kept, "transmission": "multicast"}
    if "transmission" in config:
        return config
    if isinstance(address, str):
        return {**config, "ip_address": address, "transmission": "unicast"}
    return {**config, "transmission": "unicast"}


def migrate_device(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "e131":
        return entry
    config = entry.get("config")
    if not isinstance(config, dict):
        return entry
    return {**entry, "config": e131_config_with_transmission(config)}


def v2_to_v3(raw: dict[str, object]) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [migrate_device(entry) for entry in devices]}
