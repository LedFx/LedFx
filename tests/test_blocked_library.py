"""Windows can refuse to load a library: Application Control, a rule of Windows or of
a company, blocks its DLL. LedFx starts without what needs it."""

import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.effects import Effect, EffectRegistry
from ledfx.errors import Invalid
from ledfx.utils import RegistryLoader
from tests.test_utilities.blocked_import import NOISE_LIBRARY, REASON, Blocker
from tests.test_utilities.virtuals_core import add_virtual, cfg, running_core

NEED_NOISE = ("noise2d", "smoke2d", "soap2d")

# In a new Python, as here everything is imported already.
START_AND_DRAW_NOISE = """
import sys
from tests.test_utilities.blocked_import import REASON, Blocker

sys.meta_path.insert(0, Blocker({refusal}(REASON)))

import ledfx.core
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Grid
from ledfx.effect_builder.program import Memory, NodeFailed, compile_program

def draw(node_type):
    nodes = [{{"id": "a", "type": node_type, "params": {{}}}}]
    if node_type == "noise":
        nodes[0]["params"]["gradient"] = "linear-gradient(90deg, #000 0%, #fff 100%)"
    document = {{"version": 1, "nodes": nodes, "output": "a"}}
    program = compile_program(read_description(document), Grid(4, 4), {{}})
    return program.draw(Memory(), 0.01, Signals({{}}, {{}}, None))

assert draw("solid").any()
try:
    draw("noise")
except NodeFailed as failed:
    assert REASON in str(failed.__cause__)
else:
    raise AssertionError("it drew noise")
"""


@pytest.mark.parametrize("refusal", ["ImportError", "OSError"])
def test_ledfx_loads_without_the_noise_library(refusal: str) -> None:
    """Only a layer of noise can't be drawn, and says why."""
    loaded = subprocess.run(
        [sys.executable, "-c", START_AND_DRAW_NOISE.format(refusal=refusal)],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert loaded.returncode == 0, loaded.stderr


@pytest.fixture(params=[ImportError, OSError])
def core(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[MagicMock]:
    """One that starts while the noise library is blocked."""
    EffectRegistry(None)  # the others are imported to stay, for the tests after this
    monkeypatch.setattr(
        sys, "meta_path", [Blocker(request.param(REASON)), *sys.meta_path]
    )
    for name in (NOISE_LIBRARY, *(f"ledfx.effects.{each}" for each in NEED_NOISE)):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delattr("pyfastnoiselite.pyfastnoiselite", raising=False)
    others = {
        type_id: effect
        for type_id, effect in Effect.registry().items()
        if type_id not in NEED_NOISE
    }
    monkeypatch.setattr(Effect, "_registry", others)
    monkeypatch.setattr(RegistryLoader, "_failed", set())
    with caplog.at_level(logging.WARNING, logger="ledfx.utils"):
        yield from running_core(monkeypatch)


def test_the_effects_that_need_it_are_missing_and_the_log_says_why_once(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    assert not set(NEED_NOISE) & set(core.effects.types())
    assert {"rainbow", "texter2d", "blender"} <= set(core.effects.types())
    EffectRegistry(None)  # as API v2 does many times: it says nothing more
    records = [*caplog.get_records("setup"), *caplog.records]
    (warning,) = [record.message for record in records]
    assert REASON in warning
    assert all(f"ledfx.effects.{each}" in warning for each in NEED_NOISE)

    with pytest.raises(Invalid):
        core.virtuals.set_effect(VirtualId("matrix"), "noise2d", cfg({}))


def test_a_light_with_such_an_effect_keeps_it_stored(core: MagicMock) -> None:
    stored = {"type": "noise2d", "config": {"zoom": 3.0}}
    light = add_virtual(
        core,
        "wall",
        "Wall",
        [["matrix", 0, 63, False]],
        effect=stored,
        effects={"noise2d": stored},
    )
    assert light.running_effect is None
    assert light.entry is not None
    assert light.entry.effect is not None
    assert light.entry.effect.model_dump(include={"type", "config"}) == stored
    assert light.entry.effects["noise2d"].config == {"zoom": 3.0}

    core.virtuals.set_effect(VirtualId("wall"), "rainbow", cfg({}))
    assert light.entry.effects["noise2d"].config == {"zoom": 3.0}
