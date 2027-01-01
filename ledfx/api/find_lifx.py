import ipaddress
import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.lifx_discovery import (
    LIFX_UDP_PORT,
    LifxSearch,
    Method,
    SeenLifx,
    find_by_ip,
    lifx_with_serial,
)
from ledfx.lifx_library import load_lifx
from ledfx.log_records import Named

_LOGGER = logging.getLogger(__name__)

# The methods a request can ask for. The answer lists what mDNS found first.
DISCOVERY_METHODS: dict[str, tuple[Method, ...]] = {
    "udp": ("udp",),
    "mdns": ("mdns",),
    "both": ("mdns", "udp"),
}

# Map lifx-async device types to internal category names
LIFX_CATEGORY_MAP = {
    "Light": "light",
    "HevLight": "light",
    "InfraredLight": "light",
    "MultiZoneLight": "strip",
    "MatrixLight": "matrix",
    "CeilingLight": "matrix",
    # Mirror's 4x13 buffer is not spatial; LedFx drives it as a 50-zone strip
    "MirrorLight": "strip",
    "Device": "light",  # Fallback for unknown types
}


class FindLifxEndpoint(RestEndpoint):
    """REST endpoint for LIFX device discovery and detection.

    GET: Discover all LIFX devices on the local network
    POST: Detect a specific LIFX device by IP address
    """

    ENDPOINT_PATH = "/api/find_lifx"

    async def _describe(self, seen: SeenLifx, auto_add: bool) -> dict[str, str | bool]:
        """The entry for a found device in the answer. Adds the device first,
        if auto_add and LedFx does not have it."""
        device_info: dict[str, str | bool] = {
            "device_type": "lifx",
            "category": LIFX_CATEGORY_MAP.get(seen.lifx_class, "light"),
            "lifx_type": seen.lifx_class,
            "label": seen.label,
            "serial": seen.serial,
            "ip": seen.ip,
            "added": False,
        }
        if auto_add:
            existing = lifx_with_serial(self._ledfx.devices, seen.serial)
            if existing is None:
                device_info["added"] = await self._add(seen)
            else:
                device_info["existing_name"] = existing.name
        device_info["discovery_method"] = seen.method
        return device_info

    async def _add(self, seen: SeenLifx) -> bool:
        """Add a found device. False if that failed."""
        await load_lifx()
        from lifx import LifxError

        try:
            # The label is the bulb's, not the user's choice: a name in use is
            # numbered rather than refused.
            device_config = {
                "name": self._ledfx.devices.first_free_name(seen.label),
                "ip_address": seen.ip,
                "serial": seen.serial,
            }
            await self._ledfx.devices.add_new_device("lifx", device_config)
        except (LifxError, OSError, ValueError) as error:
            _LOGGER.warning("LIFX add failed for %s: %s", Named(seen.label), error)
            return False
        _LOGGER.info(
            "LIFX added: %s (%s) at %s", Named(seen.label), seen.serial, seen.ip
        )
        return True

    async def get(self, request: web.Request) -> web.Response:
        """
        Discover all LIFX devices on the local network.

        Query parameters:
            method (optional): Discovery method - "udp" (default), "mdns", or "both"
            discovery_timeout (optional): How long to wait for replies (seconds)
            broadcast_address (optional): UDP broadcast address for discovery
                                          (e.g., "192.168.1.255")
            add (optional): If "true", automatically add discovered devices

        Returns:
            {
                "status": "success",
                "method": "udp",
                "devices": [
                    {
                        "device_type": "lifx",
                        "category": "matrix",
                        "lifx_type": "CeilingLight",
                        "label": "Living Room",
                        "serial": "d073d5xxxxxx",
                        "ip": "192.168.1.100",
                        "added": true,
                        "discovery_method": "udp"
                    },
                    ...
                ]
            }
        """
        method = request.query.get("method", "udp").lower()
        if method not in DISCOVERY_METHODS:
            _LOGGER.warning("Invalid discovery method: %s", method)
            return await self.invalid_request(
                f"Invalid discovery method '{method}'. Must be one of: {', '.join(DISCOVERY_METHODS)}"
            )

        # Read fresh values from global config (allows frontend to update before discovery)
        config_timeout = self._ledfx.config.lifx_discovery_timeout
        config_broadcast = self._ledfx.config.lifx_broadcast_address
        _LOGGER.debug(
            "LIFX config values: timeout=%s, broadcast=%s",
            config_timeout,
            config_broadcast,
        )

        try:
            discovery_timeout = float(
                request.query.get("discovery_timeout", config_timeout)
            )
            if not (0 < discovery_timeout <= 300):
                _LOGGER.warning(
                    "Invalid discovery_timeout value: %s", discovery_timeout
                )
                return await self.invalid_request(
                    "Invalid discovery_timeout: must be greater than 0 and at most 300 seconds"
                )
        except (ValueError, TypeError):
            _LOGGER.warning(
                "Invalid discovery_timeout: non-numeric value: %s",
                request.query.get("discovery_timeout"),
            )
            return await self.invalid_request(
                "Invalid discovery_timeout: must be a numeric value"
            )

        broadcast_address = request.query.get("broadcast_address", config_broadcast)
        try:
            ipaddress.IPv4Address(broadcast_address)
        except ipaddress.AddressValueError:
            _LOGGER.warning("Invalid broadcast_address: %s", broadcast_address)
            return await self.invalid_request(
                f"Invalid broadcast_address: {broadcast_address}"
            )

        auto_add = request.query.get("add", "").lower() == "true"

        _LOGGER.info(
            "LIFX discovery starting: method=%s, timeout=%.0fs, "
            "broadcast_address=%s, auto_add=%s",
            method,
            discovery_timeout,
            broadcast_address,
            auto_add,
        )

        async def describe(seen: SeenLifx) -> dict[str, str | bool]:
            return await self._describe(seen, auto_add)

        scans = await LifxSearch(self._ledfx.mdns, describe).run(
            DISCOVERY_METHODS[method], discovery_timeout, broadcast_address
        )
        devices = [device for scan in scans for device in scan.found]
        return await self.bare_request_success(
            {
                "method": method,
                "devices": devices,
            }
        )

    async def post(self, request: web.Request) -> web.Response:
        """
        Detect LIFX device type from IP address.

        Request body:
            {
                "ip_address": "192.168.1.100"
            }

        Returns:
            {
                "device_type": "lifx",
                "category": "matrix",
                "lifx_type": "MatrixLight",
                "label": "Living Room",
                "serial": "d073d5xxxxxx",
                "ip": "192.168.1.100"
            }
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            _LOGGER.warning("Failed to decode JSON in LIFX POST request")
            return await self.json_decode_error()

        ip_address = data.get("ip_address")

        if not ip_address or not isinstance(ip_address, str):
            _LOGGER.warning("Missing required ip_address in LIFX POST request")
            return await self.invalid_request(
                'Required string attribute "ip_address" was not provided'
            )

        try:
            ipaddress.IPv4Address(ip_address)
        except ipaddress.AddressValueError:
            _LOGGER.warning("Invalid IPv4 address: %s", ip_address)
            return await self.invalid_request(
                "Invalid ip_address: must be a valid IPv4 address"
            )

        await load_lifx()
        from lifx import LifxError

        try:
            device = await find_by_ip(ip=ip_address, port=LIFX_UDP_PORT)

            if device is None:
                _LOGGER.warning("No LIFX device found at %s", ip_address)
                return await self.invalid_request(
                    f"No LIFX device found at {ip_address}"
                )

            # Use context manager to ensure cleanup and auto-populate label
            async with device:
                lifx_type = type(device).__name__
                category = LIFX_CATEGORY_MAP.get(lifx_type, "light")
                label = device.label or "Unknown"
                serial = device.serial
                ip = device.ip

            response = {
                "device_type": "lifx",
                "category": category,
                "lifx_type": lifx_type,
                "label": label,
                "serial": serial,
                "ip": ip,
            }

            _LOGGER.info(
                "LIFX discovery: %s (%s) at %s -> lifx (%s)",
                Named(label),
                serial,
                ip,
                category,
            )

            return await self.bare_request_success(response)

        except (LifxError, OSError) as e:
            _LOGGER.warning(
                "LIFX discovery failed for %s: %s",
                ip_address,
                e,
            )
            return await self.invalid_request(
                f"Failed to detect LIFX device at {ip_address}: {e}"
            )
