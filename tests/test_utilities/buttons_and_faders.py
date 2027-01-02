"""Buttons and faders outside LedFx that a test sets up."""

from unittest.mock import MagicMock

from ledfx.actions import Action
from ledfx.controls.mappings import ControlMapping, ControlMappingSettings


def set_up(
    core: MagicMock, message: str, action: Action, **sends: float
) -> ControlMapping:
    """What sends this OSC message does this now. sends: sends_at_bottom and
    sends_at_top of a fader."""
    control = {"type": "osc", "message": message, **sends}
    settings = ControlMappingSettings.model_validate(
        {"control": control, "action": action}
    )
    return core.controls.create(settings)


def change(core: MagicMock, mapping: ControlMapping, **changes: object) -> None:
    stored = mapping.model_dump(exclude={"id"}) | changes
    core.controls.update(mapping.id, ControlMappingSettings.model_validate(stored))
