import logging
from collections.abc import Mapping
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.api.v1_blender import (
    checked_in_v1,
    config_in_v1,
    model_in_v1,
    settings_in_v1,
    taken_from_v1,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.randomize import randomize_effect_config
from ledfx.errors import Conflict, Invalid, ensure_writable
from ledfx.old_effect_types import current_effect_type
from ledfx.virtuals import EffectRejected, Virtual, restarts_effect

_LOGGER = logging.getLogger(__name__)


def process_fallback(fallback: object) -> float | None:
    """converts the fallback param to a sanitized value

    Args:
        fallback (None, Bool, float, int): Fallback behaviour
            - None: No fallback
            - Bool: True uses a default fallback time, False no fallback
            - float/int: fallback time in seconds

    Returns:
        float:None: Sanitized falback time or None
    """
    if isinstance(fallback, bool):
        # True: a long default, so a caller that forgets a time and an effect
        # that never exits by itself can't leave the virtual stuck.
        return 300.0 if fallback else None
    if isinstance(fallback, (int, float)) and fallback > 0:
        return fallback
    return None


class EffectsEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/virtuals/{virtual_id}/effects"

    def _known_effect(self, effect_type: object) -> bool:
        return isinstance(effect_type, str) and self._ledfx.effects.lights_can_run(
            effect_type
        )

    def _checked_config(
        self, virtual: Virtual, effect_type: str, sent: dict[str, object]
    ) -> tuple[PluginConfig, dict[str, EffectPart] | None]:
        """The settings a client sent for an effect, and the parts that it gets: None
        for those it had last, when the client changes none. A setting that has the
        value of the saved color or gradient the virtual last used there stays linked
        to it. Raises ValidationError."""
        checked = checked_in_v1(self._ledfx.effects, effect_type, sent)
        values = checked.as_dict()
        kept = self._ledfx.palette.with_ids_kept(
            virtual.get_effects_config(effect_type),
            {name: values.get(name, value) for name, value in sent.items()},
        )
        before = self._ledfx.virtuals.parts_as_last(virtual, effect_type)
        settings, parts = taken_from_v1(
            effect_type, checked.with_values(**kept).as_dict(), before
        )
        changed = None if parts == before else parts
        return PluginConfig.model_validate(settings), changed

    async def get(self, virtual_id: str) -> web.Response:
        """
        Get active effect configuration for a virtual.

        Parameters:
        - virtual_id (str): The ID of the virtual.

        Returns:
        - web.Response: The response containing the active effect configuration.

        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        response: dict[str, object]
        effect = virtual.running_effect
        if effect is not None:
            response = {
                "effect": {
                    "config": config_in_v1(effect),
                    "name": effect.name,
                    "type": effect.type,
                }
            }
        else:
            response = {"effect": {}}

        return await self.bare_request_success(response)

    async def put(self, virtual_id: str, request: web.Request) -> web.Response:
        """
        Update the config of the active effect of a virtual.

        Args:
            virtual_id (str): The ID of the virtual.
            request (web.Request): The request object with effect `config` and `type`. An empty `config` resets the effect config.

        Returns:
            web.Response: The HTTP response object.
        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        if virtual.running_effect is None:
            return await self.invalid_request(
                f"Virtual {virtual_id} has no active effect"
            )

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        effect_config = data.get("config")
        # Without a type, the config updates the active effect.
        effect_type = current_effect_type(data.get("type", virtual.active_effect.type))
        if not self._known_effect(effect_type):
            return await self.invalid_request(f"Unknown effect type: {effect_type}")
        if effect_config is None:
            effect_config = dict[str, object]()
        if effect_config == "RANDOMIZE":
            effect_type = virtual.active_effect.type
            effect_class = self._ledfx.effects.get_class(effect_type)
            effect_config = randomize_effect_config(
                model_in_v1(effect_class), ["brightness"]
            )
        if not isinstance(effect_config, dict):
            return await self.invalid_request("'config' must be an object")

        fallback = process_fallback(data.get("fallback", None))

        if fallback is not None and virtual.streaming:
            # v1-compat: patch_effect has no streamed-to check (set_effect has
            # one), and v1 answers it here, before it knows which one it calls.
            error_message = (
                f"Unable to set effect: Virtual {virtual_id} being streamed to"
            )
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message, "error", resp_code=409)

        # The same type updates the running effect; another type replaces it.
        virtuals = self._ledfx.virtuals
        vid = VirtualId(virtual_id)
        try:
            # v1-compat: safe mode answers before a bad config does.
            ensure_writable(self._ledfx)
            running = virtual.active_effect
            if running.type == effect_type:
                # v1-compat: check the merged settings first, for pydantic's
                # error list; the manager is handed typed values.
                stored, before = running.stored_config, running.to_store().parts
                shown = settings_in_v1(effect_type, running.config.as_dict(), before)
                checked = checked_in_v1(
                    self._ledfx.effects, effect_type, {**shown, **effect_config}
                ).as_dict()
                settings, parts = taken_from_v1(effect_type, checked, before)
                sent, _ = taken_from_v1(effect_type, effect_config, {})
                # v1-compat: the patch holds the checked values of the keys sent.
                patch = PluginConfig.model_validate(
                    self._ledfx.palette.with_ids_kept(
                        stored.as_dict(),
                        {k: settings.get(k, v) for k, v in sent.items()},
                    )
                )
                if fallback is not None and restarts_effect(running, patch):
                    # v1-compat: a color change with a fallback restarts the
                    # effect as a fallback; the manager's patch has no fallback.
                    virtual = virtuals.set_effect(
                        vid,
                        effect_type,
                        stored.with_values(**patch.as_dict()),
                        parts=parts,
                        fallback=fallback,
                    )
                else:
                    # v1-compat: any fallback is dropped when nothing restarts.
                    virtual = virtuals.patch_effect(vid, patch)
                    for name in before.keys() | parts.keys():
                        if parts.get(name) != before.get(name):
                            virtuals.set_part(vid, name, parts.get(name))
            else:
                # v1-compat: check the raw settings for pydantic's error list.
                config, parts = self._checked_config(
                    virtual, effect_type, effect_config
                )
                virtual = virtuals.set_effect(
                    vid, effect_type, config, parts=parts, fallback=fallback
                )
        except ValidationError as err:
            return await self.validation_error(err)
        except (Invalid, Conflict) as err:
            error_message = f"Unable to set effect: {err}"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message, "warning")

        effect = virtual.active_effect
        effect_response = {
            "config": config_in_v1(effect),
            "name": effect.name,
            "type": effect.type,
        }
        response = {"status": "success", "effect": effect_response}
        return await self.bare_request_success(response)

    async def post(self, virtual_id: str, request: web.Request) -> web.Response:
        """
        Set the active effect of a virtual.

        Parameters:
        - virtual_id (str): The ID of the virtual.
        - request (web.Request): The request object containing the effect `type` and `config` (optional). An empty config resets the effect config.

        Returns:
        - web.Response: The HTTP response object.
        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        effect_type = current_effect_type(data.get("type"))
        if effect_type is None:
            return await self.invalid_request(
                "Required attribute 'type' was not provided"
            )
        if not self._known_effect(effect_type):
            return await self.invalid_request(f"Unknown effect type: {effect_type}")

        effect_config = data.get("config")
        if effect_config == "RANDOMIZE":
            effect_class = self._ledfx.effects.get_class(effect_type)
            effect_config = randomize_effect_config(
                model_in_v1(effect_class),
                ["brightness", "background_color", "background_brightness"],
            )
        elif effect_config is not None and not isinstance(effect_config, dict):
            return await self.invalid_request("'config' must be an object")

        fallback = process_fallback(data.get("fallback", None))
        try:
            # v1-compat: safe mode answers before a bad config does.
            ensure_writable(self._ledfx)
            # v1-compat: without a config the type's stored one applies; check
            # it here (a stale one answers 400) and hand the manager typed values.
            vid = VirtualId(virtual_id)
            parts: Mapping[str, EffectPart] | None = None  # those it had last
            if effect_config is None:
                config = self._ledfx.effects.validate_config(
                    effect_type, virtual.get_effects_config(effect_type)
                )
            else:
                config, parts = self._checked_config(
                    virtual, effect_type, effect_config
                )
            virtual = self._ledfx.virtuals.set_effect(
                vid, effect_type, config, parts=parts, fallback=fallback
            )
        except ValidationError as err:
            return await self.validation_error(err)
        except EffectRejected as err:
            error_message = f"Unable to set effect {err.effect} on {virtual_id}: {err}"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)
        except Conflict as err:
            error_message = f"Unable to set effect: {err}"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message, "error", resp_code=409)

        effect = virtual.active_effect
        effect_response = {
            "config": config_in_v1(effect),
            "name": effect.name,
            "type": effect.type,
        }
        response = {"status": "success", "effect": effect_response}
        return await self.bare_request_success(response)

    async def delete(self, virtual_id: str) -> web.Response:
        """
        Deletes a virtual effect with the given ID.

        Args:
            virtual_id (str): The ID of the virtual effect to delete.

        Returns:
            web.Response: The response indicating the success or failure of the deletion.
        """
        if self._ledfx.virtuals.get(virtual_id) is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        self._ledfx.virtuals.clear_effect(VirtualId(virtual_id))
        response: dict[str, object] = {"status": "success", "effect": {}}
        return await self.bare_request_success(response)
