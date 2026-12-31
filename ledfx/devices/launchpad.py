import logging
from dataclasses import dataclass
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import TypedDict, override

import ledfx.devices.launchpad_lib as launchpad
from ledfx.configuration.fields import X_REQUIRED, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import ICON, Device, SubVirtual
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.finders import LAUNCHPAD_FINDER
from ledfx.messages import Message

# import timeit


_LOGGER = logging.getLogger(__name__)

# A pad group: its name, icon, pixel ranges and rows.
Segment = tuple[str, str, list[list[int]], int]


@dataclass(frozen=True)
class LaunchpadModel:
    """A Launchpad LedFx can drive, and how its MIDI ports are found."""

    name: str
    # Found in the MIDI port names.
    search: str
    # Which of the matching ports.
    number: int
    pad: launchpad.LaunchpadBase


launchpads = [
    LaunchpadModel("Launchpad Mk2", "mk2", 0, launchpad.LaunchpadMk2()),
    LaunchpadModel("Launchpad Mini Mk3", "minimk3", 1, launchpad.LaunchpadMiniMk3()),
    # Its ports on a Linux that numbers them: "Launchpad Mini MK3 MIDI 2".
    LaunchpadModel(
        "Launchpad Mini Mk3", "launchpad mini mk3", 1, launchpad.LaunchpadMiniMk3()
    ),
    LaunchpadModel("Launchpad Pro Mk3", "promk3", 0, launchpad.LaunchpadProMk3()),
    LaunchpadModel("Launchpad Pro", "pad pro", 0, launchpad.LaunchpadPro()),
    LaunchpadModel("Launchpad X", "launchpad X", 1, launchpad.LaunchpadLPX()),
    LaunchpadModel("Launchpad X", "LPX", 1, launchpad.LaunchpadLPX()),
    LaunchpadModel("Launchpad S", "Launchpad S", 0, launchpad.LaunchpadS()),
    # The red and green Minis, Mk1 and Mk2, take the messages of a Launchpad S.
    # Keep this below the Mini Mk3, which has the same words in its port names.
    LaunchpadModel("Launchpad Mini", "Launchpad Mini", 0, launchpad.LaunchpadS()),
]


class LaunchpadDescription(TypedDict):
    """The Launchpad find_launchpad found: its size, name and pad groups."""

    pixels: int
    rows: int
    name: str
    segments: list[Segment]


def attached_launchpad() -> LaunchpadModel | None:
    """The first Launchpad whose MIDI ports are present, without opening
    them. Blocks: run it off the loop."""
    probe = launchpad.LaunchpadBase()
    for model in launchpads:
        _LOGGER.info(
            "Searching for %s on %s with %s", model.name, model.number, model.search
        )
        if probe.Check(model.number, model.search):
            return model
    return None


def find_launchpad() -> LaunchpadDescription | None:
    model = attached_launchpad()
    if model is None:
        return None
    return LaunchpadDescription(
        pixels=model.pad.layout["pixels"],
        rows=model.pad.layout["rows"],
        name=model.name,
        segments=model.pad.segments,
    )


def open_launchpad() -> LaunchpadModel:
    """Open the attached Launchpad's MIDI ports. Blocks: run it off the
    loop. Raises OutputNotReady if none is attached or it does not open,
    and OutputUnsupported if LedFx cannot drive it."""
    probe = launchpad.Launchpad()
    for model in launchpads:
        _LOGGER.info(
            "Validating %s on %s with %s", model.name, model.number, model.search
        )
        if not probe.Check(model.number, model.search):
            continue
        try:
            if not model.pad.Open(model.number, model.search):
                _LOGGER.error(" - %s: ERROR", model.name)
                raise OutputNotReady(
                    f"{model.name} did not open",
                    told=Message(
                        "launchpad_not_opened",
                        "The Launchpad could not be opened. Is another program using it?",
                    ),
                )
            _LOGGER.info(" - %s: OK", model.name)
            if not model.pad.supported:
                raise OutputUnsupported(
                    f"{model.name} is not supported",
                    told=Message(
                        "launchpad_not_supported",
                        "LedFx does not support this Launchpad.",
                    ),
                )
        except Exception:
            # Open opens the output port, then the input, then sets a mode:
            # whichever failed, let go of what did open.
            model.pad.Close()
            raise
        _LOGGER.info(
            "Launchpad %s device class: %s",
            model.name,
            model.pad.__class__.__name__,
        )
        return model
    raise OutputNotReady(
        "no Launchpad is connected",
        told=Message("launchpad_not_connected", "No Launchpad is connected."),
    )


def close_launchpad(model: LaunchpadModel) -> None:
    """Close the MIDI ports of a Launchpad open_launchpad opened, for which
    no output was made. Blocks: run it off the loop."""
    model.pad.Close()


class LaunchpadOutput:
    """An open Launchpad: each frame is sent to it as MIDI."""

    def __init__(self, model: LaunchpadModel, device: "LaunchpadDevice") -> None:
        self.model = model
        # Read for each frame: its alpha_options and diag config.
        self.device = device
        self.pixel_count = device.pixel_count

    def send(self, frame: NDArray[np.generic]) -> None:
        config = self.device.config
        if not self.model.pad.flush(frame, config.alpha_options, config.diag):
            raise OutputLost(
                f"Error in Launchpad {self.model.name} flush",
                told=Message(
                    "launchpad_connection_lost",
                    "The connection to the Launchpad was lost.",
                ),
            )

    def close(self) -> None:
        """Blank the pads, then close the MIDI ports, even if blanking
        fails. Blocks: run it off the loop."""
        config = self.device.config
        try:
            self.model.pad.flush(
                np.zeros((self.pixel_count, 3)), config.alpha_options, config.diag
            )
        finally:
            _LOGGER.info("Closing Launchpad")
            self.model.pad.Close()


class LaunchpadDevice(Device[LaunchpadOutput]):
    """Launchpad device support"""

    NAME = "Launchpad"
    SUMMARY = (
        "The pads of a Novation Launchpad connected to the computer that LedFx runs on."
    )
    FINDER = LAUNCHPAD_FINDER
    ONLY_COUNT_WHEN_ADDED = ("create_segments",)
    # A MIDI message waits for the USB port.
    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        # The output blanks the pads it was opened for when it closes: a
        # new count reopens it, so the old pads are blanked first.
        pixel_count: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Number of pads",
                help="How many pads and buttons light up, including the ones along the "
                "edges. It's 81 for most Launchpads.",
            ),
        ] = Field(
            81,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        rows: Annotated[
            int,
            InForms(
                help="How many rows of pads and buttons it has, including the ones "
                "along the edges. It's 9 for most Launchpads."
            ),
        ] = Field(
            9,
            description="Number of individual rows",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        icon_name: Annotated[str, ICON] = Field(
            "launchpad", description="Icon for the device*"
        )
        create_segments: Annotated[
            bool,
            InForms(
                title="Also make a light for each group of pads",
                help="Only when you add the Launchpad. Each group can then have an "
                "effect of its own.",
            ),
        ] = Field(False, description="Auto-Generate a virtual for each segments")
        alpha_options: Annotated[
            bool,
            InForms(
                title="Shorter messages",
                help="For a Launchpad S or an older Mini: LedFx sends less data for "
                "each picture. Turn it off if pads show the wrong colors.",
                advanced=True,
            ),
        ] = Field(False, description="Dark and dangerous features of the damned")
        diag: Annotated[
            bool,
            InForms(
                title="Write times to the log",
                help="Writes to the log how long LedFx takes to send each picture. Only "
                "useful for finding out why a Launchpad lags.",
                advanced=True,
            ),
        ] = Field(False, description="enable timing diagnostics in logger")

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Closing blanks it.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        _LOGGER.info("Launchpad device created")

    @override
    async def _connect(self, attempt: OpenAttempt) -> LaunchpadOutput:
        """Open the attached Launchpad, off the loop: finding its MIDI
        ports blocks."""
        model = await self._run_blocking(open_launchpad, discard=close_launchpad)
        return LaunchpadOutput(model, self)

    @override
    async def _disconnect(self, output: LaunchpadOutput) -> None:
        """Blank and close the Launchpad, off the loop: MIDI blocks."""
        _LOGGER.info("Deactivating Launchpad")
        await self._run_blocking(output.close)

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A virtual for each pad group of the Launchpad (create_segments)."""
        _LOGGER.info("Doing post creation things")
        if not self.config.create_segments:
            return []
        # Off the loop: listing the MIDI ports blocks.
        model = await self._run_blocking(attached_launchpad)
        if model is None:
            _LOGGER.warning("No Launchpad available, not creating segments")
            return []
        segments = model.pad.segments
        if len(segments) == 0:
            _LOGGER.warning("No segments defined in %s", model.pad.__class__.__name__)
            return []
        sub_virtuals: list[SubVirtual] = []
        for name, icon_name, pixel_ranges, rows in segments:
            sub_virtuals.append(
                SubVirtual(
                    # The pad group's name is fixed per model.
                    part=name.lower(),
                    name=name,
                    icon_name=icon_name,
                    pixel_ranges=[(start, end) for start, end in pixel_ranges],
                    rows=rows,
                )
            )
        return sub_virtuals
