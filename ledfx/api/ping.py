import logging

from aiohttp import web
from icmplib import async_ping

from ledfx.api import RestEndpoint
from ledfx.devices.addresses import address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady

_LOGGER = logging.getLogger(__name__)


class InfoEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/ping/{device_id}"

    async def get(self, device_id) -> web.Response:
        """
        Retrieves ping statistics for a specific device.

        Args:
            device_id (str): The ID of the device.

        Returns:
            web.Response: The response containing ping statistics.
        """
        device = self._ledfx.devices.get(device_id)

        if device is None:
            return await self.invalid_request(f"Device {device_id} was not found")
        ip_address = getattr(device.config, "ip_address", None)
        if not ip_address:
            return await self.invalid_request(f"Device {device_id} has no IP address")

        try:
            ping_target = await look_up(ip_address, self._ledfx.thread_executor)
        except OutputNotReady as error:
            return await self.invalid_request(str(error))
        ping = await async_ping(
            address=address_text(ping_target),
            count=10,
            privileged=False,
            timeout=0.500,
        )
        response = {
            "max_ping": ping.max_rtt,
            "avg_ping": ping.avg_rtt,
            "min_ping": ping.min_rtt,
            "packetlosspercent": ping.packet_loss,
        }
        return await self.bare_request_success(response)
