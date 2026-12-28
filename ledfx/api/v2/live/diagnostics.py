"""How fast a virtual is drawn, and what its WLEDs say of themselves."""

from typing import TYPE_CHECKING, Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.ids import VirtualIdParam
from ledfx.api.v2.models.live import (
    ClientMessage,
    DeviceDiagnostics,
    Ok,
    VirtualDiagnostics,
)
from ledfx.devices.wled import WLEDDevice, WledInfo
from ledfx.devices.wled_reports import WledReport, WledSettings
from ledfx.frame_times import FrameTimes

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

live = LiveRouter(tag="diagnostics")


class SubscribeVirtualDiagnostics(ClientMessage):
    """Hear about once a second how fast a virtual is drawn.

    It is measured while someone listens, for every effect, whatever its setting
    diag says. What a WLED says of itself is up to 15 seconds old: LedFx asks each at
    most every 10 seconds, however many listen. Nothing is sent while the virtual is
    not drawn: it is off, or has no effect.
    """

    type: Literal["subscribe_virtual_diagnostics"]
    virtual_id: VirtualIdParam


@live.on(sends=[VirtualDiagnostics])
def subscribe_virtual_diagnostics(
    message: SubscribeVirtualDiagnostics, connection: Connection, ledfx: LedFxDep
) -> Ok:
    ledfx.virtuals.get_or_raise(message.virtual_id)

    def send(times: FrameTimes) -> None:
        diagnostics = VirtualDiagnostics(
            id=message.id,
            fps=round(times.fps, 1),
            target_fps=times.target_fps,
            sends_frames=times.sends_frames,
            render_ms_average=times.draw_s_average * 1000,
            render_ms_min=times.draw_s_min * 1000,
            render_ms_max=times.draw_s_max * 1000,
            longest_gap_ms=times.longest_gap_s * 1000,
            late_ms_average=times.late_s_average * 1000,
            late_ms_max=times.late_s_max * 1000,
            slow_lane=times.is_late_work,
            devices=_devices(ledfx, message.virtual_id),
        )
        connection.send_newest(message.id, diagnostics.as_json())

    connection.on_close(ledfx.frame_timer.watch(message.virtual_id, send))
    _devices(ledfx, message.virtual_id)  # begins to count, for the first message
    return Ok(id=message.id)


def _devices(ledfx: "LedFxCore", virtual_id: str) -> list[DeviceDiagnostics]:
    """What each WLED of the virtual says, in the order of its segments."""
    virtual = ledfx.virtuals.get(virtual_id)
    if virtual is None:
        return []
    device_ids = dict.fromkeys(segment[0] for segment in virtual.segments)
    devices = (ledfx.devices.get(device_id) for device_id in device_ids)
    return [
        _shown(device.id, ledfx.wled_reports.latest(device))
        for device in devices
        if isinstance(device, WLEDDevice)
    ]


def _shown(device_id: str, report: WledReport) -> DeviceDiagnostics:
    info = report.info or WledInfo()
    settings = report.settings or WledSettings()
    return DeviceDiagnostics(
        device_id=device_id,
        sent_fps=None if report.sent_fps is None else round(report.sent_fps, 1),
        fps=info.leds.fps,
        firmware_version=info.ver,
        pixel_count=info.leds.count,
        name=info.name,
        rssi_dbm=info.wifi.rssi,
        signal_percent=info.wifi.signal,
        wifi_sleeps=settings.wifi.sleep,
    )
