"""The effect type of a saved effect.

Each saved effect is a type of its own, as Rainbow is one, so that presets,
scenes and the history of a light need no rule for it. These types belong to one
core and never enter the registry of the whole process.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, cast

from pydantic import (
    ConfigDict,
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
from ledfx.log_records import Named

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


# A validation context: check the settings as they are, and mend nothing.
_AS_THEY_ARE = {"as_they_are": True}


class SavedEffectConfig(Effect.Config):
    """The settings that every saved effect has. Its dials come on top."""

    # A dial may be called model_dump_speed. read_description refuses the names
    # that are taken.
    model_config = ConfigDict(protected_namespaces=())

    @model_validator(mode="before")
    @classmethod
    def _take_what_fits(cls, settings: object, info: ValidationInfo) -> object:
        """The effect can have changed since a light, a scene or a preset stored
        its settings, so those are mended. What a client sends has a context, and
        is refused."""
        if info.context or not isinstance(settings, Mapping):
            return settings
        return fitting_settings(cls, settings)


def fitting_settings(
    model: type[SavedEffectConfig], settings: Mapping[str, object]
) -> dict[str, object]:
    """settings as the effect takes them now. A setting it doesn't have, or no
    longer, is left out. A number outside the range of its dial goes to the
    nearest end; any other value that doesn't fit is left out, which gives the
    dial its default."""
    fitting = {
        name: value for name, value in settings.items() if name in model.model_fields
    }
    try:
        model.model_validate(fitting, context=_AS_THEY_ARE)
    except ValidationError as refused:
        dials = model.model_fields.keys() - Effect.Config.model_fields.keys()
        for error in refused.errors():
            name = str(error["loc"][0])
            if name not in dials:
                continue  # a common setting: refused, as for every other effect
            limits = error.get("ctx", {})
            if "ge" in limits or "le" in limits:
                fitting[name] = limits.get("ge", limits.get("le"))
            else:
                fitting.pop(name, None)
    return fitting


@dataclass(frozen=True)
class EffectChange:
    """What a change of a saved effect means for the settings that are stored for
    it."""

    model: type[SavedEffectConfig]
    # The default of each dial before and now, where it changed.
    defaults: Mapping[str, tuple[object, object]]

    def of_unturned_dials(self, settings: Mapping[str, object]) -> dict[str, object]:
        """The new value of each dial in settings that was never turned. Lights and
        scenes store every setting, so one at its old default follows the new."""
        return {
            name: now
            for name, (before, now) in self.defaults.items()
            if name in settings and settings[name] == before
        }

    def fitting(self, settings: Mapping[str, object]) -> dict[str, object]:
        return fitting_settings(self.model, settings)

    def settled(self, settings: Mapping[str, object]) -> dict[str, object]:
        """The settings of a light or a scene, for the effect as it is now."""
        return self.fitting({**settings, **self.of_unturned_dials(settings)})

    def loses_something_of(self, settings: Mapping[str, object]) -> bool:
        """Whether a value in settings no longer fits."""
        followed = {**settings, **self.of_unturned_dials(settings)}
        return self.fitting(followed) != followed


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
        super().config_updated(config)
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


def become(
    saved_type: type[SavedEffect], name: str, description: Description
) -> EffectChange:
    """Give a saved effect's type its name and what it draws. The type stays the
    same one, so that an effect that runs takes it over with its next
    update_config."""
    before = _dial_defaults(getattr(saved_type, "CONFIG_MODEL", SavedEffectConfig))
    model = _config_model(saved_type.__name__, dial_fields(description))
    saved_type.NAME = Named(name)
    saved_type.DESCRIPTION = description
    saved_type.CONFIG_MODEL = model
    now = _dial_defaults(model)
    changed = {
        dial: (before[dial], now[dial])
        for dial in before.keys() & now.keys()
        if before[dial] != now[dial]
    }
    return EffectChange(model, changed)


def _dial_defaults(model: type[SavedEffectConfig]) -> dict[str, object]:
    return {
        name: field.default
        for name, field in model.model_fields.items()
        if name not in Effect.Config.model_fields
    }


def _config_model(
    effect_id: str, dials: Mapping[str, tuple[object, object]]
) -> type[SavedEffectConfig]:
    # create_model's overloads can't take fields built at runtime
    build = cast("Callable[..., type[SavedEffectConfig]]", create_model)
    return build(f"Config_{effect_id}", __base__=SavedEffectConfig, **dials)
