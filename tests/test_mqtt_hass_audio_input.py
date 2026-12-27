"""The audio input that Home Assistant is told of, with inputs that open."""

from unittest.mock import MagicMock

from ledfx.integrations.mqtt_hass import MQTT_HASS
from tests.test_audio_input_choice import (
    plug_in,
    stream_closed_after,
    with_a_stand_in,
)
from tests.test_utilities.fake_portaudio import FakePortAudio, portaudio

__all__ = ["portaudio", "stream_closed_after"]  # fixtures


def published_input(core: MagicMock) -> str:
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": "ha"})
    client = MagicMock()
    MQTT_HASS(core, config, False, None)._publish_audio_input(client)
    return client.publish.call_args.args[1]


def test_the_chosen_input_is_published_while_another_stands_in(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)

    assert published_input(core) == "ALSA: mic"


def test_the_stand_in_is_published_when_the_chosen_input_is_gone(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)

    plug_in(portaudio, core, "line")

    assert published_input(core) == "ALSA: line"


def test_no_input_is_published_when_the_stand_in_does_not_play(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)
    plug_in(portaudio, core, "line")

    core.audio_service.source.deactivate()

    assert published_input(core) == "None"
