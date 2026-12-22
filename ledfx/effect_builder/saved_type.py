"""The effect type of a saved effect.

Each saved effect is a type of its own, as Rainbow is one, so that presets,
scenes and the history of a light need no rule for it. These types belong to one
core and never enter the registry of the whole process.
"""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, ClassVar, Self, cast

from pydantic import (
    ModelWrapValidatorHandler,
    ValidationError,
    ValidationInfo,
    create_model,
    model_validator,
)
from typing_extensions import override

from ledfx.configuration.plugin import PluginConfig
from ledfx.effect_builder.description import Description
from ledfx.effect_builder.dials import dial_fields, with_dials
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.program import palette_ids
from ledfx.effect_builder.version import version_of
from ledfx.effects import Effect

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


class SavedEffectConfig(Effect.Config):
    """The settings that every saved effect has. Its dials come on top."""

    @model_validator(mode="wrap")
    @classmethod
    def _start_unfitting_dials_again(
        cls,
        settings: object,
        handler: ModelWrapValidatorHandler[Self],
        info: ValidationInfo,
    ) -> Self:
        """The effect can have changed since a light, a scene or a preset stored
        its settings: a dial whose value no longer fits takes its default. What
        a client sends has a context, and is refused."""
        try:
            return handler(settings)
        except ValidationError as refused:
            unfitting = {error["loc"][0] for error in refused.errors() if error["loc"]}
            dials = cls.model_fields.keys() - Effect.Config.model_fields.keys()
            if info.context or not isinstance(settings, Mapping):
                raise
            if not unfitting <= dials:
                raise
            fitting = {
                name: value for name, value in settings.items() if name not in unfitting
            }
        return handler(fitting)


@Effect.no_registration
class SavedEffect(BuiltEffect):
    """Runs one saved effect. Each has a subclass, from new_saved_type."""

    CATEGORY = "My effects"
    # Blur runs across the rows of a matrix, and a background is a layer here.
    HIDDEN_KEYS: ClassVar[tuple[str, ...]] = (
        "blur",
        "background_color",
        "background_brightness",
    )
    DESCRIPTION: ClassVar[Description]
    CONFIG_MODEL: ClassVar[type[SavedEffectConfig]]

    @override
    def __init_subclass__(cls, **kwargs: object) -> None:
        """Not registered, unlike every other effect: see above."""

    def __init__(self, ledfx: "LedFxCore", config: Mapping[str, object]) -> None:
        # config_updated puts the version with the dials in its place.
        super().__init__(ledfx, config, version_of(self.DESCRIPTION, ledfx.palette))

    @override
    @classmethod
    def config_model(cls) -> type[SavedEffectConfig]:
        return cls.CONFIG_MODEL

    @override
    def config_updated(self, config: PluginConfig) -> None:
        description = with_dials(self.DESCRIPTION, dict(config))
        self.go_over_to(version_of(description, self._ledfx.palette))

    @override
    def uses_palette_entry(self, palette_id: str) -> bool:
        return super().uses_palette_entry(palette_id) or palette_id in palette_ids(
            self.DESCRIPTION
        )


def new_saved_type(effect_id: str) -> type[SavedEffect]:
    """The type of the saved effect effect_id. Call become before it is used."""
    return type(effect_id, (SavedEffect,), {"__module__": __name__})


def become(saved_type: type[SavedEffect], name: str, description: Description) -> None:
    """Give a saved effect's type its name and what it draws. The type stays the
    same one, so that an effect that runs takes it over with its next
    update_config."""
    saved_type.NAME = name
    saved_type.DESCRIPTION = description
    saved_type.CONFIG_MODEL = _config_model(
        saved_type.__name__, dial_fields(description)
    )


def _config_model(
    effect_id: str, dials: Mapping[str, tuple[object, object]]
) -> type[SavedEffectConfig]:
    # create_model's overloads can't take fields built at runtime
    build = cast("Callable[..., type[SavedEffectConfig]]", create_model)
    return build(f"Config_{effect_id}", __base__=SavedEffectConfig, **dials)
