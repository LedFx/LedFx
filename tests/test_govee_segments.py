"""A Govee frame counts its segments in one byte: the setting stops at 255."""

from unittest.mock import MagicMock

import numpy as np
import pytest
from ledfx_senders.encoders import encode_govee
from pydantic import ValidationError

from ledfx.configuration.lenient import lenient_validate
from ledfx.devices.govee import MAX_SEGMENTS, Govee

LAMP = {"name": "lamp", "ip_address": "127.0.0.1"}


def test_the_most_segments_a_frame_can_hold_is_the_limit() -> None:
    encode_govee(np.zeros((MAX_SEGMENTS, 3), dtype=np.uint8), False)
    with pytest.raises(ValueError):
        encode_govee(np.zeros((MAX_SEGMENTS + 1, 3), dtype=np.uint8), False)


def test_more_segments_are_refused() -> None:
    Govee.Config.model_validate({**LAMP, "pixel_count": MAX_SEGMENTS})
    with pytest.raises(ValidationError):
        Govee.Config.model_validate({**LAMP, "pixel_count": MAX_SEGMENTS + 1})


def test_a_stored_light_with_more_segments_loads_with_one() -> None:
    """Such a light could never be sent a frame; the value is set aside."""
    quarantine = MagicMock()
    stored: dict[str, object] = {**LAMP, "pixel_count": 300}
    config = lenient_validate(Govee.Config, stored, "devices.0.config", quarantine)
    assert config is not None
    assert config.pixel_count == 1
    quarantine.assert_called_once()
