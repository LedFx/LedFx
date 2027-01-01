"""Twinkly lights: strings, curtains, matrices and the others that take a color
for each LED over the network. (Squares have a type of their own,
twinkly_squares.)"""

import asyncio
import logging
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from typing import Annotated, Literal

import numpy as np
from ledfx_senders import TwinklySender
from numpy.typing import NDArray
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import override

from ledfx.configuration.fields import InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import (
    WHITE_LED_LINES,
    WHITE_LEDS,
    MatrixShape,
    NetworkedDevice,
    Preparation,
)
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.devices.session_watch import SessionAnswer, SessionWatch
from ledfx.devices.twinkly_client import (
    FULL_BRIGHTNESS,
    Brightness,
    LedPosition,
    LightBusy,
    LightInfo,
    LightState,
    NoAnswer,
    OddAnswer,
    RequestRefused,
    TwinklyClient,
    TwinklyError,
)
from ledfx.devices.utils.rgbw_conversion import OutputMode
from ledfx.errors import RefusedConfig
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

# The light's UDP port for real-time frames.
FRAME_PORT = 7777
# Seconds that putting back what the light did before may take in all: less
# than a device has to close its output (Device.OUTPUT_CLOSE_TIMEOUT_S).
PUT_BACK_TIMEOUT_S = 3.0
# LEDs this close to each other, in a layout that is 2 wide and 1 high, are in
# the same column or row. A row of 16 Squares has its columns 0.016 apart.
SAME_LINE = 0.005

# For each byte of an LED, its channel of the frame.
RGB_ON_THE_WIRE = (0, 1, 2)
WHITE_FIRST_ON_THE_WIRE = (3, 0, 1, 2)

# Product codes of the controllers with another API, where they don't answer
# this one, and of the Lightwall.
NOT_LED_BY_LED = re.compile(r"TWPRO|TWPLUS|TWP1000ETH|TWDJ")
# The edition of 2018 with red, warm white and blue LEDs.
RED_WHITE_BLUE = re.compile(r"TW\d+[GW]EUP")
# How many color bytes a frame of each version can carry: those of the 255 LEDs
# that a byte can count, one datagram, and 256 fragments of 900 bytes.
MOST_COLOR_BYTES = {1: 255 * 3, 2: 65507 - 10, 3: 256 * 900}
# The modes a light may be in that LedFx has left without putting it back, besides
# the one from before: with no frames, real-time mode ends in "movie".
LEFT_BY_LEDFX = ("rt", "movie")


def what_went_wrong(error: TwinklyError) -> Message | None:
    """For people. None when the light didn't answer: LedFx says that by itself."""
    if isinstance(error, NoAnswer):
        return None
    if isinstance(error, RequestRefused):
        return Message(
            "twinkly_request_refused", "The Twinkly refused LedFx's request."
        )
    return Message(
        "twinkly_answer_not_understood", "LedFx could not read the Twinkly's answer."
    )


def refuse_unsupported(info: LightInfo) -> None:
    """Raise OutputUnsupported, with the reason, for a light that LedFx can't
    drive."""
    what = f"product code {info.product_code!r}, LEDs {info.led_profile!r}"
    if NOT_LED_BY_LED.match(info.product_code):
        raise OutputUnsupported(
            what,
            told=Message(
                "twinkly_pro_not_supported",
                "LedFx can't control Twinkly Pro, Plus and Lightwall because their "
                "LEDs can't be set individually.",
            ),
        )
    if info.product_code.startswith("TMD"):
        raise OutputUnsupported(
            what,
            told=Message(
                "twinkly_music_without_leds", "The Twinkly Music dongle has no LEDs."
            ),
        )
    if info.led_profile == "AWW":
        raise OutputUnsupported(
            what,
            told=Message(
                "twinkly_gold_and_silver_not_supported",
                "LedFx can't control Twinkly Gold and Silver lights because they have "
                "no red, green and blue LEDs.",
            ),
        )
    if info.led_profile == "RBW" or RED_WHITE_BLUE.match(info.product_code):
        raise OutputUnsupported(
            what,
            told=Message(
                "twinkly_color_order_unknown",
                "LedFx can't control this 2018 Twinkly with red, warm white and blue "
                "LEDs because the order of its colors is unknown.",
            ),
        )
    if info.led_profile not in ("RGB", "RGBW"):
        raise OutputUnsupported(
            what,
            told=Message(
                "twinkly_led_kind_unknown",
                "LedFx doesn't know the kind of LEDs this Twinkly has.",
            ),
        )
    if info.led_count * len(info.led_profile) > MOST_COLOR_BYTES[info.frame_version]:
        raise OutputUnsupported(
            f"{what}, {info.led_count} of them",
            told=Message(
                "twinkly_with_too_many_leds",
                "LedFx can't control this many LEDs on this Twinkly.",
            ),
        )


@dataclass(frozen=True)
class Placement:
    """Which pixel of the device each LED shows, on a grid of rows (one, for a
    strip). A pixel may have no LED."""

    source_pixels: tuple[int, ...]
    rows: int
    columns: int

    @property
    def pixel_count(self) -> int:
        return self.rows * self.columns


def in_a_strip(led_count: int) -> Placement:
    return Placement(tuple(range(led_count)), rows=1, columns=led_count)


def lines_of(places: NDArray[np.float64]) -> NDArray[np.intp]:
    """Which line, counted from the lowest place, each place is on."""
    order = np.argsort(places)
    starts_a_line = np.diff(places[order], prepend=places[order[0]]) > SAME_LINE
    lines = np.empty(len(places), dtype=np.intp)
    lines[order] = np.cumsum(starts_a_line)
    return lines


def on_a_grid(positions: Sequence[LedPosition]) -> Placement | None:
    """The LEDs on the grid they form, seen from the front, or None if they
    form none: two of them share a place, or most places are empty, as those of
    a tree somebody mapped with the phone. Panels in an L leave some empty."""
    if len(positions) < 4:
        return None
    columns = lines_of(np.array([led["x"] for led in positions], dtype=np.float64))
    from_below = lines_of(np.array([led["y"] for led in positions], dtype=np.float64))
    width, height = int(columns.max()) + 1, int(from_below.max()) + 1
    if width == 1 or height == 1 or width * height > 2 * len(positions):
        return None
    source_pixels = (height - 1 - from_below) * width + columns
    if len(np.unique(source_pixels)) != len(positions):
        return None
    return Placement(tuple(source_pixels.tolist()), rows=height, columns=width)


def place(info: LightInfo, positions: Sequence[LedPosition]) -> Placement:
    """Where the light's LEDs go: on their grid, or else in a strip."""
    if not positions:
        return in_a_strip(info.led_count)
    if len(positions) != info.led_count:
        _LOGGER.warning(
            "A Twinkly has %s LEDs, but a layout of %s: LedFx uses it as a strip",
            info.led_count,
            len(positions),
        )
        return in_a_strip(info.led_count)
    return on_a_grid(positions) or in_a_strip(info.led_count)


@dataclass(frozen=True)
class FoundLight:
    """What a light reported, and the address it answered at."""

    address: IPv4Address
    info: LightInfo
    placement: Placement


class TwinklyOutput:
    """A light in real-time mode."""

    def __init__(
        self,
        client: TwinklyClient,
        sender: TwinklySender,
        output_mode: OutputMode,
        info: LightInfo,
        started_at: float,
    ) -> None:
        self.client = client
        self.sender = sender
        self._output_mode = output_mode
        self._info = info
        self._started_at = started_at
        # Whether somebody turned the light off or took it over, and it has not
        # streamed since.
        self.was_given_away = False

    def send(self, frame: NDArray[np.generic]) -> None:
        self.sender.send(self._output_mode.apply(frame))

    def close(self) -> None:
        self.sender.close()

    async def ask_for_real_time(self) -> SessionAnswer:
        answer = await self.client.ask_for_real_time(
            self._started_at,
            uptime_unit_s=1.0 if self._info.frame_version == 1 else 0.001,
        )
        if answer is SessionAnswer.GIVEN_AWAY:
            self.was_given_away = True
        elif answer is SessionAnswer.STREAMS:
            self.was_given_away = False
        return answer


class TwinklyDevice(NetworkedDevice[ConnectionlessOutput[TwinklyOutput]]):
    """A Twinkly light. What it is and where its LEDs are is read from it
    before each connect (_prepare_at). Its frames go over UDP: a send that
    fails shows the device offline, and the output keeps sending
    (ConnectionlessOutput). A light that restarted, or left real-time mode for
    want of frames, is started again (SessionWatch).

    When its output closes, the light goes back to the mode and the brightness
    it had, unless somebody else took it over or turned it off."""

    NAME = "Twinkly"
    SUMMARY = "Twinkly strings, curtains, trees and other lights, but not Squares."
    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    class Config(NetworkedDevice.Config):
        layout: Annotated[
            Literal["Automatic", "Strip"],
            OutputSetting(),
            InForms(
                help="Whether effects see the light as a picture or as one long strip.",
                labels={"Automatic": "Automatic", "Strip": "Strip"},
                choice_help={
                    "Automatic": "A picture if the LEDs form a grid, as in a curtain.",
                    "Strip": "In the order of the cable, even if the LEDs form a grid.",
                },
                advanced=True,
            ),
        ] = Field(
            "Automatic",
            description="Automatic: a matrix if the light's LEDs form a grid, "
            "otherwise a strip. Strip: always a strip, in the order of the cable",
        )
        white_mode: Annotated[
            Literal["Zero", "Brighter", "Accurate"],
            OutputSetting(),
            replace(
                WHITE_LEDS,
                help="For RGB+W lights, which have white LEDs beside the red, green and "
                "blue ones. Other lights ignore this.",
                choice_help={
                    mode: line
                    for mode, line in WHITE_LED_LINES.items()
                    if mode != "None"
                },
            ),
        ] = Field(
            "Accurate",
            description="How the white LEDs of an RGB+W light are used. "
            "Other lights have none",
        )
        # Read from the light, not set by the user: left out of the schema.
        # pixel_count is None until the light has been read.
        pixel_count: SkipJsonSchema[int | None] = Field(None, ge=1)
        rows: SkipJsonSchema[int] = Field(1, ge=1)

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        # What the light last reported. Guarded by device_lock.
        self._light: FoundLight | None = None
        # What the light at an address did before LedFx took it over, until
        # it is put back; loop only.
        self._before: tuple[IPv4Address, LightState] | None = None
        # The brightness that the light at an address refused to take back,
        # though it does by itself what it did; loop only.
        self._brightness_owed: tuple[IPv4Address, Brightness] | None = None
        # Watches the light of the output, while there is one; loop only.
        self._watch: SessionWatch | None = None

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # It goes back to what it did before.
        return False

    @property
    @override
    def stays_black(self) -> bool:
        # As above, and also when no frames come for a while.
        return False

    @property
    @override
    def pixel_count(self) -> int:
        return self.config.pixel_count or 1

    def _light_here(self) -> FoundLight | None:
        """What the light at the device's address reported, if it was read. At
        another address it may be another light."""
        with self.device_lock:
            light = self._light
            if light is None or light.address != self.destination:
                return None
            return light

    @property
    @override
    def matrix_shape(self) -> MatrixShape | None:
        light = self._light_here()
        if light is None or light.placement.rows == 1:
            return None
        return MatrixShape(rows=light.placement.rows, columns=light.placement.columns)

    @property
    @override
    def max_refresh_rate(self) -> int:
        """No faster than the light says it can show. Some firmware says 1,
        which is wrong."""
        light = self._light_here()
        reported = None if light is None else light.info.frame_rate
        if reported is None or not math.isfinite(reported) or reported <= 1:
            return self.config.refresh_rate
        return min(self.config.refresh_rate, int(reported))

    @override
    def config_updated(self, config: NetworkedDevice.Config) -> None:
        super().config_updated(config)
        light = self._light_here()
        if light is not None:
            # What the light reported wins over an edit.
            self._keep_size(light.placement)

    def _keep_size(self, placement: Placement) -> None:
        """Have the config hold the size of placement."""
        size = {"pixel_count": placement.pixel_count, "rows": placement.rows}
        if self.config.model_dump(include=set(size)) != size:
            self._set_config_values(**size)

    @override
    async def async_initialize(self) -> None:
        """Look the address up, and read the light when it is added, so that
        its size is known before its virtual is made, and one that LedFx can't
        drive is refused. A light that was read before is read again only when
        its output opens: that needs a login, which ends another app's."""
        if self.config.pixel_count is not None:
            await super().async_initialize()
            return
        try:
            await self._prepare_after_adding()
        except OutputUnsupported as refusal:
            raise RefusedConfig(
                refusal.told
                or Message(
                    "twinkly_kind_not_supported", "LedFx can't control this Twinkly."
                ),
                setting="ip_address",
            ) from None
        except OutputNotReady as reason:
            _LOGGER.info("Device %s: not read: %s", self.log_name, reason)

    async def _read_light(self, address: IPv4Address, layout: str) -> FoundLight:
        async with TwinklyClient(address) as client:
            info = await client.read_info()
            refuse_unsupported(info)
            if info.led_count < 1:
                raise OutputNotReady(
                    f"it reported {info.led_count} LEDs",
                    told=Message(
                        "twinkly_reports_no_leds", "The Twinkly reports no LEDs."
                    ),
                )
            if layout == "Strip":
                return FoundLight(address, info, in_a_strip(info.led_count))
            if not client.is_logged_in:
                await client.log_in()
            positions = await client.read_positions()
        return FoundLight(address, info, place(info, positions))

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Read what the light is and where its LEDs are, and store its
        size."""
        with self.device_lock:
            layout = self.config.layout
        try:
            with self._asking(destination, no_answer=NoAnswer, answered=LightBusy):
                light = await self._read_light(destination, layout)
        except TwinklyError as error:
            if (
                isinstance(error, RequestRefused)
                and error.status == 404
                and self.config.pixel_count is None
            ):
                raise OutputUnsupported(
                    f"no Twinkly that LedFx knows: {error}",
                    told=Message(
                        "twinkly_not_recognized",
                        "This isn't a Twinkly that LedFx can control. The LEDs of "
                        "Twinkly Pro, Plus and Lightwall can't be set individually.",
                    ),
                ) from error
            told = what_went_wrong(error)
            raise OutputNotReady(f"could not read it: {error}", told=told) from error
        rate_before = self.max_refresh_rate
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("the config changed while reading it")
            size_before = (self.config.pixel_count, self.config.rows)
            self._light = light
            self._keep_size(light.placement)
        self._log_what_it_is(light)
        # Outside device_lock: the virtuals take their own locks.
        placement = light.placement
        if size_before != (placement.pixel_count, placement.rows):
            # The device's own virtual takes the rows.
            self._context.events.fire_event(
                DeviceGeometryChangedEvent(self.id, rows=placement.rows)
            )
        elif self.max_refresh_rate != rate_before:
            self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))

    def _log_what_it_is(self, light: FoundLight) -> None:
        info, placement = light.info, light.placement
        _LOGGER.info(
            "Device %s: Twinkly %s, %s %s LEDs on %s x %s pixels, frame version %s",
            self.log_name,
            info.product_code,
            info.led_count,
            info.led_profile,
            placement.columns,
            placement.rows,
            info.frame_version,
        )
        if info.is_in_group:
            _LOGGER.info(
                "Device %s is in a Twinkly group. LedFx drives this light alone: "
                "add the others too, and span them with a virtual",
                self.log_name,
            )

    def _open_sender(
        self, light: FoundLight, frame_token: bytes, white_mode: str
    ) -> tuple[TwinklySender, OutputMode]:
        is_rgbw = light.info.led_profile == "RGBW"
        sender = TwinklySender(
            destination=light.address,
            port=FRAME_PORT,
            version=light.info.frame_version,
            token=frame_token,
            pixel_count=light.placement.pixel_count,
            source_pixels=light.placement.source_pixels,
            channel_order=WHITE_FIRST_ON_THE_WIRE if is_rgbw else RGB_ON_THE_WIRE,
        )
        return sender, OutputMode("RGB", white_mode if is_rgbw else "None")

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ConnectionlessOutput[TwinklyOutput]:
        with self.device_lock:
            light = self._light
            white_mode = self.config.white_mode
            # Used for this connect only: the light may be mapped anew, or
            # changed for another, before the next one.
            self._prepare_again()
        if light is None:
            raise OutputNotReady("it has not been read")
        try:
            with self._asking(destination, no_answer=NoAnswer, answered=LightBusy):
                stream = await self._start_real_time(light, white_mode)
        except TwinklyError as error:
            told = what_went_wrong(error)
            raise OutputNotReady(
                f"could not start real-time mode: {error}", told=told
            ) from error
        output = ConnectionlessOutput(stream, self._supervisor, self.log_name)
        self._watch = SessionWatch(
            self._context.loop,
            self.log_name,
            ask=lambda: self._ask_and_renew(stream),
            frames_sent=lambda: output.frames_sent,
            report_forgotten=lambda: self._supervisor.report_lost(
                output,
                "the Twinkly left real-time mode",
                told=Message(
                    "twinkly_stopped_streaming",
                    "The Twinkly stopped showing LedFx's colors.",
                ),
            ),
            unanswered_when_away=2,
            sends_fail=lambda: output.failing,
        )
        return output

    async def _start_real_time(
        self, light: FoundLight, white_mode: str
    ) -> TwinklyOutput:
        """Switch the light to real-time mode, at full brightness."""
        started_at = time.monotonic()
        client = TwinklyClient(light.address)
        try:
            await client.log_in()
            await self._remember_state(client, light.address)
            sender, output_mode = self._open_sender(
                light, client.login.frame_token, white_mode
            )
        except BaseException:
            await client.close()
            raise
        stream = TwinklyOutput(client, sender, output_mode, light.info, started_at)
        try:
            await client.set_mode("rt")
            await self._shine_at_full_brightness(client)
        except BaseException:
            # Also when LedFx stops meanwhile: the light may have switched.
            await self._stop_real_time(stream)
            raise
        return stream

    async def _remember_state(
        self, client: TwinklyClient, address: IPv4Address
    ) -> None:
        """Keep what the light does now, unless that is LedFx's own doing: it
        could not be put back the last time, and nobody has changed it since."""
        state = await client.read_state()
        if self._before is not None:
            address_before, before = self._before
            if (
                address_before == address
                and (
                    state.mode in LEFT_BY_LEDFX
                    or (state.mode, state.effect_id) == (before.mode, before.effect_id)
                )
                and state.brightness in (FULL_BRIGHTNESS, before.brightness)
            ):
                return
        if state.mode == "rt":
            # Left by an app that ended without a word. With no frames, the
            # light would go back to this by itself.
            state = LightState("movie", None, state.brightness)
        if self._brightness_owed is not None:
            address_then, brightness = self._brightness_owed
            if address_then == address and state.brightness == FULL_BRIGHTNESS:
                state = replace(state, brightness=brightness)
        self._before = (address, state)

    async def _shine_at_full_brightness(self, client: TwinklyClient) -> None:
        if self._before is None:
            return
        brightness = self._before[1].brightness
        if brightness is None or brightness == FULL_BRIGHTNESS:
            return
        try:
            await client.set_brightness(FULL_BRIGHTNESS)
        except RequestRefused as refusal:
            _LOGGER.warning("Device %s stays dimmed: %s", self.log_name, refusal)

    async def _ask_and_renew(self, stream: TwinklyOutput) -> SessionAnswer:
        """Ask the light whether it still streams, and log in again before its
        token gets too old, without closing the output."""
        answer = await stream.ask_for_real_time()
        client = stream.client
        if answer is not SessionAnswer.STREAMS or not client.should_renew_login():
            return answer
        try:
            await client.log_in()
            # In the executor: it waits for a frame being sent.
            await self._run_blocking(stream.sender.set_token, client.login.frame_token)
            await client.set_mode("rt")
        except TwinklyError as error:
            _LOGGER.info(
                "Device %s: could not renew its login: %s", self.log_name, error
            )
            # Its old token may be gone: open the output anew.
            return SessionAnswer.FORGOT
        return SessionAnswer.STREAMS

    @override
    async def _disconnect(self, output: ConnectionlessOutput[TwinklyOutput]) -> None:
        if self._watch is not None:
            await self._watch.stop()
            self._watch = None
        await self._stop_real_time(output.sender)

    async def _stop_real_time(self, stream: TwinklyOutput) -> None:
        """Have the light do again what it did before, and close the stream
        even if it does not answer."""
        try:
            async with asyncio.timeout(PUT_BACK_TIMEOUT_S):
                await self._put_back(stream)
        except (TwinklyError, TimeoutError) as error:
            _LOGGER.warning(
                "Device %s may not do what it did before LedFx: %r",
                self.log_name,
                error,
            )
        finally:
            stream.close()
            await stream.client.close()

    async def _put_back(self, stream: TwinklyOutput) -> None:
        """Have the light do again what it did before, unless somebody else has
        it now. What it does not take is kept for the next output."""
        self._brightness_owed = None
        if self._before is None:
            return
        address, before = self._before
        answer = await stream.ask_for_real_time()
        if answer is SessionAnswer.NO_ANSWER:
            raise NoAnswer("the light does not answer")
        if answer is SessionAnswer.UNCLEAR:
            raise OddAnswer("the light does not say whether it still streams")
        if not stream.was_given_away:
            if answer is SessionAnswer.FORGOT:
                await stream.client.log_in()
            if before.brightness is not None:
                try:
                    await stream.client.set_brightness(before.brightness)
                except RequestRefused as refusal:
                    self._brightness_owed = (address, before.brightness)
                    _LOGGER.warning(
                        "Device %s keeps its brightness: %s", self.log_name, refusal
                    )
            await stream.client.set_mode(before.mode, before.effect_id)
        self._before = None
