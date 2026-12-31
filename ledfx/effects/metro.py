import asyncio
import importlib
import timeit
from typing import Annotated, ClassVar

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, CoercedInt, Color, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.settings import BackgroundColor
from ledfx.loop_thread import start_on_loop
from ledfx.utils import Graph

try:
    # Availability probe: Graph imports bokeh's submodules when it draws.
    importlib.import_module("bokeh")

    bokeh_available = True
except ImportError:
    bokeh_available = False

try:
    import psutil

    psutil_available = True
except ImportError:
    psutil_available = False

# Metro intent is to flash a pattern on led strips so end users can look for
# sync between separate light strips due to protocol, wifi conditions or other
# Best configured as a copy virtual across mutliple devices, however uses a
# common derived time base and step count so that seperate devices / virtuals
# with common configurations will be in sync


async def _write_graphs(
    turn: asyncio.Lock,
    folder: str,
    callbacks: Graph,
    cpu: Graph | None,
    cpu_secs: float,
) -> None:
    """Draw and write the graphs of a measurement in the executor: the first
    one loads bokeh, and no light may wait for that. The next measurement has
    the same files, so it waits for its turn."""
    async with turn:
        await asyncio.to_thread(callbacks.dump_graph, folder, only_jitter=True)
        if cpu is not None:
            await asyncio.to_thread(
                cpu.dump_graph, folder, f"{cpu_secs} secs", jitter=True
            )


class MetroEffect(AudioReactiveEffect):
    NAME = "Metro"
    CATEGORY = "Diagnostic"
    SUMMARY = (
        "Flashes at a steady pace, to test how well lights stay in sync, "
        "whatever the music does. "
        f"{FLASHING_NOTE}"
    )
    SEARCH_WORDS = ("metronome", "delay", "latency", "diagnostic")
    HIDDEN_KEYS: ClassVar[list[str]] = ["background_brightness", "blur", "mirror"]
    if not bokeh_available or not psutil_available:
        HIDDEN_KEYS.append("capture")

    start_time = timeit.default_timer()

    class Config(AudioReactiveEffect.Config):
        pulse_period: Annotated[
            CoercedInt,
            InForms(
                title="Time between flashes (seconds)",
                help="From the start of one flash to the start of the next.",
            ),
        ] = Field(1, description="Time between flash in seconds", ge=1, le=10)
        pulse_ratio: Annotated[
            CoercedFloat,
            InForms(
                title="Length of a flash",
                help="What share of that time the light is on.",
                percent_of=1,
            ),
        ] = Field(0.3, description="Flash to blank ratio", ge=0.1, le=0.9)
        steps: Annotated[
            CoercedInt,
            InForms(
                title="Steps",
                help="How many different flashes there are. The first is the whole "
                "light, and each one after that has more and smaller parts.",
            ),
        ] = Field(4, description="Steps of pattern division to loop", ge=1, le=6)
        background_color: BackgroundColor = Field(
            "#000000", description="Background color"
        )
        flash_color: Annotated[
            Color,
            InForms(
                title="Color of the flash",
                help="What the LEDs show while they are on.",
            ),
        ] = Field("#FFFFFF", description="Flash color")
        capture: Annotated[
            bool,
            InForms(
                title="Measure LedFx",
                help="While it's on, LedFx records how evenly it draws. When you "
                "switch it off, it saves this as graphs in its settings folder. The "
                "log shows where.",
            ),
        ] = Field(False, description="graph capture, on to start, off to dump")
        cpu_secs: Annotated[
            CoercedFloat,
            InForms(
                help="How often LedFx checks how busy the processor is, while Measure "
                "LedFx is on."
            ),
        ] = Field(
            1.0, description="Window over which to measure CPU usage", ge=0.1, le=1.0
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        self.was_flash = False
        self.graph_callbacks = None
        self.graph_cpu = None
        self.turn_to_write = asyncio.Lock()
        self.cores = 0
        self.last_cpu = 0.0
        super().__init__(ledfx, config.with_values(capture=False))

    def on_activate(self, pixel_count):
        pass

    def config_updated(self, config):
        super().config_updated(config)
        self.flash_color = np.array(parse_color(self.config.flash_color), dtype=float)

        self.cycle_threshold = self.config.pulse_period * (self.config.pulse_ratio)
        if self.config.capture and self.graph_callbacks is None:
            # start a capture sequence, generate base graphs
            self.graph_callbacks = Graph(
                "Metro Callback Timing", ["Audio", "Render"], points=5000
            )
            self.cores = psutil.cpu_count()
            # zero the local timer and prime cpu measurement
            self.last_cpu = timeit.default_timer()
            psutil.cpu_percent(percpu=True)
            cpu_keys = [f"CPU {i}" for i in range(self.cores)]
            self.graph_cpu = Graph(
                "Metro CPU Usage",
                cpu_keys,
                points=1000,
                y_title="CPU %",
                y_axis_max=100.0,
            )
        elif not self.config.capture and self.graph_callbacks is not None:
            # Effect.update_config already holds self.lock while it calls this
            # hook, so render cannot touch graph_cpu here. Taking the lock again
            # would deadlock: it is a threading.Lock, not reentrant.
            start_on_loop(
                self._ledfx.loop,
                _write_graphs(
                    self.turn_to_write,
                    self._ledfx.config_dir,
                    self.graph_callbacks,
                    self.graph_cpu,
                    self.config.cpu_secs,
                ),
            )
            self.graph_callbacks = None
            self.graph_cpu = None

        if self.graph_callbacks:
            # Y value does not matter as we are only looking at jitter
            self.graph_callbacks.append_tag("Config Update", 10.0)

    def audio_data_updated(self, data):
        if self.graph_callbacks is not None:
            # value does not matter as we are only looking at jitter
            self.graph_callbacks.append_by_key("Audio", 1.0)

    def render(self):
        now = timeit.default_timer()
        if self.graph_callbacks is not None:
            # value does not matter as we are only looking at jitter
            self.graph_callbacks.append_by_key("Render", 1.0)

        pass_time = now - self.start_time
        cycle_time = pass_time % self.config.pulse_period

        if cycle_time > self.cycle_threshold:
            if self.was_flash:
                self.pixels[0 : self.pixel_count] = 0  # get_pixels adds the background
                self.was_flash = False
        else:
            if not self.was_flash:
                step_count = (
                    int(pass_time / self.config.pulse_period) % self.config.steps
                )
                if step_count == 0:
                    self.pixels[0 : self.pixel_count] = self.flash_color
                else:
                    # Each part needs an LED that is on and one that is off.
                    step_div = min(
                        pow(2, step_count - 1), max(1, self.pixel_count // 2)
                    )
                    chunk = int(self.pixel_count / (step_div))
                    for blocks in range(step_div):
                        start_pixel = blocks * chunk
                        end_pixel = start_pixel + max(1, int(chunk / 2) - 1)
                        self.pixels[start_pixel:end_pixel] = self.flash_color
                self.was_flash = True

        if self.graph_cpu is not None and now - self.last_cpu > self.config.cpu_secs:
            cpu = psutil.cpu_percent(percpu=True)
            for i in range(self.cores):
                self.graph_cpu.append_by_key(f"CPU {i}", cpu[i])
            self.last_cpu = now
