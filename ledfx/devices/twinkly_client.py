"""The HTTP API of a Twinkly light (/xled/v1/), as far as LedFx uses it.

Written from the published description:
https://xled-docs.readthedocs.io/en/latest/rest_api.html
"""

import base64
import binascii
import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from types import TracebackType
from typing import Annotated, Literal, NotRequired, Self, TypeVar

import aiohttp
from pydantic import Field, TypeAdapter
from typing_extensions import TypedDict

from ledfx.devices.session_watch import SessionAnswer

_LOGGER = logging.getLogger(__name__)

HTTP_PORT = 80
# Seconds a request may take: longer for the layout of a big light than for a
# question, which is asked again.
REQUEST_TIMEOUT_S = 5.0
QUESTION_TIMEOUT_S = 2.0
# The code of a reply that says all went well.
SUCCESS = 1000
# The share of a token's life after which a light is logged in to again: after
# 3 h 48 min of 4 hours.
RENEW_AFTER_SHARE = 0.95
# How much shorter than LedFx had it open a light's uptime can be without a
# restart: in seconds, as a light of the first generation counts whole ones, and
# as a share, as no two clocks run at the same speed.
UPTIME_SLACK_S = 1.0
UPTIME_SLACK_SHARE = 0.001
# The firmware families of the first generation. Later ones name theirs; most
# of the first don't.
FIRST_GENERATION = frozenset("ABCDEHJK")
# The first firmware of the second generation that takes a frame in fragments.
FIRST_WITH_FRAGMENTS = (2, 4, 14)


class TwinklyError(Exception):
    """A request to the light failed. The text never holds the token, nor the
    text of an aiohttp error, whose request has the token in its headers."""


class NoAnswer(TwinklyError):
    """The light did not answer in time, or is busy or still starting."""


class LightBusy(NoAnswer):
    """The light answered that it can't now (HTTP 5xx)."""


class RequestRefused(TwinklyError):
    """The light answered that it does not do this: with an HTTP status, or
    with a code of its own in a reply that has the status 200."""

    def __init__(self, reason: str, *, status: int) -> None:
        super().__init__(reason)
        self.status = status


class OddAnswer(TwinklyError):
    """The answer is not one of a Twinkly."""


class CodeReply(TypedDict):
    code: NotRequired[int]


class LoginReply(TypedDict):
    authentication_token: str
    authentication_token_expires_in: NotRequired[float]
    # Tells whether the light is a real one. Only given back.
    challenge_response: NotRequired[
        Annotated[str, Field(validation_alias="challenge-response")]
    ]


class GroupReply(TypedDict):
    mode: NotRequired[str]


class GestaltReply(TypedDict):
    """The parts of a light's information that LedFx reads. Its bytes_per_led
    is not one: a light of the first generation says 4 and takes 3."""

    number_of_led: int
    product_code: NotRequired[str]
    led_profile: NotRequired[str]
    fw_family: NotRequired[str]
    frame_rate: NotRequired[float]
    # Seconds in the first generation, milliseconds later.
    uptime: NotRequired[float]
    group: NotRequired[GroupReply]


class FirmwareReply(TypedDict):
    version: str


class ModeReply(TypedDict):
    mode: str


class EffectReply(TypedDict):
    effect_id: int


class Brightness(TypedDict):
    # A light whose dimming is disabled shines at its brightest, whatever the
    # value.
    mode: Literal["enabled", "disabled"]
    value: int


class LedPosition(TypedDict):
    """x goes from -1 to 1, y from 0 to 1 and up."""

    x: float
    y: float


class LayoutReply(TypedDict):
    coordinates: list[LedPosition]


ReplyT = TypeVar("ReplyT")
CODE_REPLY = TypeAdapter(CodeReply)
LOGIN_REPLY = TypeAdapter(LoginReply)
GESTALT_REPLY = TypeAdapter(GestaltReply)
FIRMWARE_REPLY = TypeAdapter(FirmwareReply)
MODE_REPLY = TypeAdapter(ModeReply)
EFFECT_REPLY = TypeAdapter(EffectReply)
BRIGHTNESS_REPLY = TypeAdapter(Brightness)
LAYOUT_REPLY = TypeAdapter(LayoutReply)

FULL_BRIGHTNESS = Brightness(mode="enabled", value=100)


@dataclass(frozen=True)
class LightInfo:
    """What a light says about itself."""

    product_code: str
    led_count: int
    # Its LEDs' colours: "RGB", "RGBW", or "AWW" of a Gold and Silver light.
    led_profile: str
    # Which of the three kinds of real-time frame it takes.
    frame_version: int
    # Frames a second it says it shows, or None when it does not say.
    frame_rate: float | None
    is_in_group: bool


@dataclass(frozen=True)
class LightState:
    """What a light does by itself: what LedFx puts back when it is done."""

    mode: str
    # Which of its effects it plays in the mode "effect", if it says so.
    effect_id: int | None
    # None of a light whose firmware can't dim.
    brightness: Brightness | None


@dataclass(frozen=True)
class Login:
    token: str = field(repr=False)
    # The 8 bytes a frame carries.
    frame_token: bytes = field(repr=False)
    # How long the light keeps the token.
    lasts_s: float
    # time.monotonic() from which the token should be renewed.
    renew_at: float
    # The light's uptime before the login, as it counts it. It tells the token's
    # age also when this computer slept, as time.monotonic() may stand still then.
    light_uptime: float | None


def frame_version(fw_family: str | None, firmware: str) -> int:
    """Which kind of real-time frame a light takes: it shows no other."""
    if fw_family is None or fw_family in FIRST_GENERATION:
        return 1
    numbers = tuple(int(number) for number in re.findall(r"\d+", firmware))
    # One that can't be read is a new one, sooner than an old one.
    return 2 if numbers and numbers < FIRST_WITH_FRAGMENTS else 3


def read_login(reply: LoginReply, asked_at: float, light_uptime: float | None) -> Login:
    token = reply["authentication_token"]
    try:
        frame_token = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError):
        frame_token = b""
    if len(frame_token) != 8:
        # Without the cause, which may quote it.
        raise OddAnswer("the light gave a token that can't be used") from None
    lasts_s = reply.get("authentication_token_expires_in", 14400.0)
    return Login(
        token,
        frame_token,
        lasts_s=lasts_s,
        renew_at=asked_at + RENEW_AFTER_SHARE * lasts_s,
        light_uptime=light_uptime,
    )


class TwinklyClient:
    """Asks one light, in one HTTP session. Only the light's information needs
    no login. A login ends the one before it, also that of another app, so
    LedFx logs in only when it has to. Loop only."""

    def __init__(self, address: IPv4Address) -> None:
        self._base_url = f"http://{address}:{HTTP_PORT}/xled/v1/"
        self._http = aiohttp.ClientSession()
        self._login: Login | None = None
        # Whether the light has accepted the last login that was asked for.
        self._login_is_verified = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.close()

    @property
    def is_logged_in(self) -> bool:
        return self._login is not None

    @property
    def login(self) -> Login:
        if self._login is None:
            raise RuntimeError("not logged in")
        return self._login

    async def _ask(
        self,
        path: str,
        reply: TypeAdapter[ReplyT],
        *,
        send: Mapping[str, str | int] | None = None,
        timeout_s: float = REQUEST_TIMEOUT_S,
    ) -> ReplyT:
        """GET path, or POST send to it if there is something to send."""
        headers: dict[str, str] = {}
        if self._login is not None:
            headers["X-Auth-Token"] = self._login.token
        try:
            async with self._http.request(
                "GET" if send is None else "POST",
                self._base_url + path,
                json=send,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout_s),
                # A redirect could take the token to another host.
                allow_redirects=False,
            ) as response:
                status = response.status
                body = await response.read()
        except (aiohttp.ClientError, TimeoutError) as error:
            raise NoAnswer(f"no answer to {path} ({type(error).__name__})") from None
        if status >= 500:
            raise LightBusy(f"HTTP {status} to {path}")
        if status != 200:
            raise RequestRefused(f"HTTP {status} to {path}", status=status)
        try:
            code = CODE_REPLY.validate_json(body).get("code", SUCCESS)
            if code != SUCCESS:
                raise RequestRefused(f"code {code} to {path}", status=status)
            return reply.validate_json(body)
        except ValueError:
            # Without the cause, which quotes the answer: maybe a token.
            raise OddAnswer(f"an answer to {path} that can't be read") from None

    async def read_info(self) -> LightInfo:
        """What the light is. Logs in only if the light wants that."""
        gestalt = await self._ask("gestalt", GESTALT_REPLY)
        firmware = await self._read_firmware()
        return LightInfo(
            product_code=gestalt.get("product_code", ""),
            led_count=gestalt["number_of_led"],
            led_profile=gestalt.get("led_profile", "RGB"),
            frame_version=frame_version(gestalt.get("fw_family"), firmware["version"]),
            frame_rate=gestalt.get("frame_rate"),
            is_in_group=gestalt.get("group", {}).get("mode", "none") != "none",
        )

    async def _read_firmware(self) -> FirmwareReply:
        """By the published description this needs no login. Not every program
        that plays a Twinkly agrees, so maybe not every firmware does."""
        try:
            return await self._ask("fw/version", FIRMWARE_REPLY)
        except RequestRefused as refusal:
            if refusal.status != 401:
                raise
        await self.log_in()
        return await self._ask("fw/version", FIRMWARE_REPLY)

    async def log_in(self) -> None:
        """Get a new token, and have the light accept it."""
        light_uptime = (await self._ask("gestalt", GESTALT_REPLY)).get("uptime")
        asked_at = time.monotonic()
        challenge = base64.b64encode(os.urandom(32)).decode()
        # From here on the light may know the old token no more, and the new one
        # not yet, also if an answer is lost.
        self._login_is_verified = False
        reply = await self._ask("login", LOGIN_REPLY, send={"challenge": challenge})
        self._login = read_login(reply, asked_at, light_uptime)
        await self._ask(
            "verify",
            CODE_REPLY,
            send={"challenge-response": reply.get("challenge_response", "")},
        )
        self._login_is_verified = True

    async def read_positions(self) -> list[LedPosition]:
        """Where each LED is, in the light's own order. Empty when the light
        does not know."""
        try:
            layout = await self._ask("led/layout/full", LAYOUT_REPLY)
        except RequestRefused as refusal:
            if refusal.status == 404:  # an old firmware
                return []
            raise
        return layout["coordinates"]

    async def read_state(self) -> LightState:
        mode = (await self._ask("led/mode", MODE_REPLY))["mode"]
        effect_id = None
        if mode == "effect":
            try:
                effect = await self._ask("led/effects/current", EFFECT_REPLY)
                effect_id = effect["effect_id"]
            except RequestRefused as refusal:
                _LOGGER.info("A Twinkly doesn't say which effect it plays: %s", refusal)
        try:
            brightness = await self._ask("led/out/brightness", BRIGHTNESS_REPLY)
        except RequestRefused as refusal:
            if refusal.status != 404:  # an old firmware
                raise
            brightness = None
        return LightState(mode, effect_id, brightness)

    async def set_mode(self, mode: str, effect_id: int | None = None) -> None:
        wanted: dict[str, str | int] = {"mode": mode}
        if effect_id is not None:
            wanted["effect_id"] = effect_id
        await self._ask("led/mode", CODE_REPLY, send=wanted)

    async def set_brightness(self, brightness: Brightness) -> None:
        # "A" is a value from 0 to 100, not a change of the value now.
        absolute = {
            "mode": brightness["mode"],
            "type": "A",
            "value": brightness["value"],
        }
        await self._ask("led/out/brightness", CODE_REPLY, send=absolute)

    async def ask_for_real_time(
        self, started_at: float, *, uptime_unit_s: float
    ) -> SessionAnswer:
        """Ask the light whether it is still in real-time mode, for the token
        the frames are sent with. started_at is time.monotonic() from before
        that mode was started, uptime_unit_s what the light counts its uptime
        in.

        Never logs in: that would end another app's login."""
        # Read before the light reads its uptime: a slow answer would look like
        # a restart otherwise.
        open_for_s = time.monotonic() - started_at
        try:
            mode = await self._mode_for_our_token()
            if mode == "rt":
                return SessionAnswer.STREAMS
            gestalt = await self._ask(
                "gestalt", GESTALT_REPLY, timeout_s=QUESTION_TIMEOUT_S
            )
        except NoAnswer:
            return SessionAnswer.NO_ANSWER
        except TwinklyError:
            return SessionAnswer.UNCLEAR
        slack_s = UPTIME_SLACK_S + UPTIME_SLACK_SHARE * open_for_s
        uptime = gestalt.get("uptime")
        if uptime is not None and uptime * uptime_unit_s < open_for_s - slack_s:
            return SessionAnswer.FORGOT  # it has restarted
        if mode is None and (
            not self._login_is_verified
            or self._has_outlived_token(uptime, uptime_unit_s)
        ):
            return SessionAnswer.FORGOT
        if mode is None or mode == "off":
            # Another app logged in, or turned it off.
            return SessionAnswer.GIVEN_AWAY
        return SessionAnswer.STOPPED

    def _has_outlived_token(self, uptime: float | None, uptime_unit_s: float) -> bool:
        """Whether the light has been up for longer than it keeps our token, or
        has restarted since it gave it."""
        since = self.login.light_uptime
        if uptime is None or since is None:
            return False
        return uptime < since or (uptime - since) * uptime_unit_s >= self.login.lasts_s

    async def _mode_for_our_token(self) -> str | None:
        """The light's mode, or None if our token is not the one it knows."""
        try:
            reply = await self._ask(
                "led/mode", MODE_REPLY, timeout_s=QUESTION_TIMEOUT_S
            )
        except RequestRefused as refusal:
            if refusal.status == 401:
                return None
            raise
        return reply["mode"]

    def should_renew_login(self) -> bool:
        return time.monotonic() >= self.login.renew_at
