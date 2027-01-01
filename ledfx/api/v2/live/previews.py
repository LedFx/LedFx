"""What the lights show, as binary messages."""

from typing import Annotated, Literal

from pydantic import Field

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.ids import DeviceIdParam, DraftIdParam, VirtualIdParam
from ledfx.api.v2.models.live import BinaryMessage, ClientMessage, Ok
from ledfx.api.v2.models.plugins import PartName
from ledfx.beat import frames_drawn
from ledfx.effect_builder.screen import SCREEN_FPS
from ledfx.preview import (
    MAX_FPS,
    MAX_SIDE,
    PreviewClient,
    PreviewFrame,
    PreviewKind,
    PreviewStream,
    id_of_part,
)

live = LiveRouter(tag="previews")

MAX_PIXELS = 2**24  # a sane end to what a client can ask for, not a target

PREVIEW_FRAME = BinaryMessage(
    kind=1,
    name="PreviewFrame",
    summary="What a light shows now.",
    data="the pixels, row by row, a byte each for red, green and blue.",
    data_type="uint8",
    values_per_cell=3,
)


class _SubscribePreview(ClientMessage):
    max_pixels: Annotated[int, Field(ge=1, le=MAX_PIXELS)] | None = Field(
        default=None,
        description="The most pixels in a frame. A larger light is scaled down in"
        " its own proportions; a smaller one is never enlarged. Null for"
        " as many as the light has.",
    )
    fps: Annotated[int, Field(ge=1, le=MAX_FPS)] = Field(
        default=30,
        description="The most frames a second. LedFx's setting preview_max_fps can"
        " lower it, and so does a light that is drawn at a lower rate: the ok"
        " says what it gets.",
    )


class SubscribeVirtualPreview(_SubscribePreview):
    """Watch what a virtual shows.

    The colors are those its lights get, or would get if the lights weren't off
    (lights_off of GET /system). The first frame comes at once: what the virtual
    shows now, unless it has shown nothing since LedFx started. A light that is
    not being drawn, as while sending_paused is on, sends no more.
    Only the newest frame waits for a slow client. When the virtual is deleted
    the frames stop; they go on if one with its id is made.

    With part, watch what the virtual's effect runs itself there, such as the mask of a
    Blender: as it hangs on the wall, before the brightness of the virtual, and whether
    or not it is to be seen in the whole. There are no frames while the effect has no
    such part.
    """

    type: Literal["subscribe_virtual_preview"]
    virtual_id: VirtualIdParam
    part: PartName | None = None


class SubscribeDraftPreview(_SubscribePreview):
    """Watch an effect that is being made, on a light or on none.

    The colors are the draft's own: before the light's brightness, and as it hangs
    on the wall, whichever way the light is turned. The frames go on when the draft
    moves to a light and back, and may change their size then. On no light, the draft
    is drawn while somebody watches, in its shape (GET /effect-drafts/{draft_id}). When
    it ends, the frames stop.
    """

    type: Literal["subscribe_draft_preview"]
    draft_id: DraftIdParam


class SubscribeDevicePreview(_SubscribePreview):
    """Watch what a device is sent, or would be if the lights weren't off.

    As for a virtual, with the frames of whichever virtuals stream to it, in
    the rows of the device's own virtual. A device that no virtual uses has no
    first frame.
    """

    type: Literal["subscribe_device_preview"]
    device_id: DeviceIdParam
    rows: Annotated[int, Field(ge=1, le=MAX_SIDE)] | None = Field(
        default=None,
        description="How many rows the pixels are cut into, in the order in which"
        " the device gets them. Pixels that don't fill the last row are left out,"
        " so 1 has them all. Null for the rows of the device's own virtual.",
    )


@live.on(sends=[PREVIEW_FRAME])
def subscribe_virtual_preview(
    message: SubscribeVirtualPreview, connection: Connection, ledfx: LedFxDep
) -> Ok:
    virtual = ledfx.virtuals.get_or_raise(message.virtual_id)
    kind, source_id = PreviewKind.VIRTUAL, str(message.virtual_id)
    if message.part is not None:
        kind, source_id = PreviewKind.PART, id_of_part(virtual.id, message.part)
    stream = PreviewStream(kind, source_id, message.max_pixels, message.fps)
    answer = _send_frames(message, stream, virtual.refresh_rate, connection, ledfx)
    # Only now that the stream is watched, so that no frame falls between.
    if message.part is not None:
        part = virtual.shown_part(message.part)
        if part is not None:
            ledfx.preview_sampler.show(stream, *part)
        return answer
    shown = virtual.shown_frame()
    if shown is not None:
        ledfx.preview_sampler.show(stream, shown, virtual.rows)
    return answer


@live.on(sends=[PREVIEW_FRAME])
def subscribe_draft_preview(
    message: SubscribeDraftPreview, connection: Connection, ledfx: LedFxDep
) -> Ok:
    draft = ledfx.drafts.get_or_raise(message.draft_id)
    stream = PreviewStream(
        PreviewKind.DRAFT, message.draft_id, message.max_pixels, message.fps
    )
    answer = _send_frames(message, stream, SCREEN_FPS, connection, ledfx)
    ledfx.drafts.draw_for_previews(draft.id)
    return answer


@live.on(sends=[PREVIEW_FRAME])
def subscribe_device_preview(
    message: SubscribeDevicePreview, connection: Connection, ledfx: LedFxDep
) -> Ok:
    device = ledfx.devices.get_or_raise(message.device_id)
    stream = PreviewStream(
        PreviewKind.DEVICE,
        message.device_id,
        message.max_pixels,
        message.fps,
        message.rows,
    )
    light_fps = frames_drawn(device.max_refresh_rate)
    answer = _send_frames(message, stream, light_fps, connection, ledfx)
    shown = device.shown_frame()
    if shown is not None:
        rows = ledfx.preview_sampler.rows_of_device(device.id)
        ledfx.preview_sampler.show(stream, shown, rows)
    return answer


def _send_frames(
    message: _SubscribePreview,
    stream: PreviewStream,
    light_fps: int,
    connection: Connection,
    ledfx: LedFxDep,
) -> Ok:
    def send(frame: PreviewFrame) -> None:
        connection.send_newest(message.id, PREVIEW_FRAME.pack(message.id, *frame))

    client = PreviewClient(connection.client_id, connection.is_obs)
    connection.on_close(ledfx.preview_sampler.watch(stream, send, client))
    fps = ledfx.preview_sampler.fps_of(stream)
    # A virtual without a device is not drawn, and has no rate.
    return Ok(id=message.id, fps=min(fps, light_fps) if light_fps else fps)
