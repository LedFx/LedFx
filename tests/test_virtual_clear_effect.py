"""Regressions for clearing a virtual's effect slots (LEDFX-V2-REL-1NZ, 3QJ)."""

import threading
from unittest.mock import MagicMock, patch

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import VirtualConfig
from ledfx.effect_transition import Transition
from ledfx.utils import RegistryLoader
from ledfx.virtuals import Virtual


def _virtual(registered: dict[str, object]) -> Virtual:
    effects = object.__new__(RegistryLoader)
    effects._objects = registered
    virtual = object.__new__(Virtual)
    virtual._id = VirtualId("v")
    virtual._ledfx = effects._ledfx = MagicMock(loop=None)
    virtual._ledfx.effects = effects
    return virtual


def test_clear_effect_missing_from_registry() -> None:
    # The id is gone from the registry; clearing must still empty the slots,
    # or every later clear_frame raises and the virtual is wedged.
    virtual = _virtual({})
    active, transition = MagicMock(id="gradient"), MagicMock(id="gradient-1")
    virtual._active_effect = active
    virtual._transition = Transition(transition, 1, first_step_s=0.1)

    virtual.clear_active_effect()
    virtual.end_transition()

    assert virtual._active_effect is None
    assert virtual._transition is None
    active._deactivate.assert_called_once()
    transition._deactivate.assert_called_once()


def test_clear_effect_leaves_reused_id_alone() -> None:
    # Ids are reused once destroyed, so a stale effect must not destroy the
    # registry entry of the newer effect that now holds its id.
    newer = MagicMock(id="gradient")
    registered: dict[str, object] = {"gradient": newer}
    virtual = _virtual(registered)
    virtual._active_effect = MagicMock(id="gradient")
    virtual._transition = Transition(MagicMock(id="gradient"), 1, first_step_s=0.1)

    virtual.clear_active_effect()
    virtual.end_transition()

    assert registered == {"gradient": newer}


def test_clear_effect_destroys_registered_effect() -> None:
    active, transition = MagicMock(id="gradient"), MagicMock(id="gradient-1")
    registered: dict[str, object] = {"gradient": active, "gradient-1": transition}
    virtual = _virtual(registered)
    virtual._active_effect = active
    virtual._transition = Transition(transition, 1, first_step_s=0.1)

    virtual.clear_active_effect()
    virtual.end_transition()

    assert registered == {}


def test_config_change_restarts_effect_under_lock() -> None:
    # The render thread clears a finished transition under the lock; an
    # unlocked restart could clear and destroy the same effect concurrently.
    virtual = _virtual({})
    virtual.lock = threading.Lock()
    virtual._config = VirtualConfig.model_validate({"name": "v"})
    virtual._active_effect = MagicMock()
    held: list[bool] = []

    def reactivate(self: Virtual) -> None:
        held.append(self.lock.locked())

    with patch.object(Virtual, "_reactivate_effect", reactivate):
        virtual.replace_config(
            VirtualConfig.model_validate({"name": "v", "grouping": 2})
        )
    assert held == [True]
