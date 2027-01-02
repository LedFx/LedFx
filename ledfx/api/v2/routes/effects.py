"""v2: the effects, built-in ones and those that people build and save."""

import asyncio
import json
from collections.abc import Mapping

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.message import as_params
from ledfx.api.v2.core.problem import ProblemDetailError, validation_problem
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.core.stored import validate_stored
from ledfx.api.v2.models.effect_node_types import EffectNodeTypes, effect_node_types
from ledfx.api.v2.models.effects import (
    AnyEffect,
    AnySavedEffect,
    BuiltinEffect,
    ChangedEffect,
    DefinitionToCheck,
    EffectBody,
    EffectRecipe,
    UnavailableEffect,
    shown_change,
    shown_saved,
)
from ledfx.api.v2.models.plugins import TypeId, effect_variant
from ledfx.api.v2.models.schema_texts import (
    node_types_with_texts,
    recipe_with_texts,
    translator,
)
from ledfx.api.v2.models.translations import LanguageTag
from ledfx.api.v2.models.usage import Usage
from ledfx.configuration.fields import RUNTIME_CONTEXT
from ledfx.configuration.plugin import PluginConfig
from ledfx.effect_builder.description import (
    Description,
    DescriptionRefused,
    read_description,
)
from ledfx.effect_builder.recipes import RECIPES
from ledfx.effects import EffectRegistry
from ledfx.errors import Invalid, ensure_writable
from ledfx.messages import Message
from ledfx.saved_effects import NOT_CHANGEABLE
from ledfx.translations import ENGLISH, TRANSLATIONS

router = Router(tag="effects")

MAX_DEFINITION_BYTES = 64 * 1024
_IN_BODY = ("body", "definition")


def checked(definition: Mapping[str, object], effects: EffectRegistry) -> Description:
    """A definition from a request. All that is wrong with it is one 422."""

    def settings_of_layer(type_id: str, settings: Mapping[str, object]) -> PluginConfig:
        """As strict as for an effect on a virtual: PUT /virtuals/…/effect."""
        effects.ensure_usable_as_layer(type_id)
        validate_stored(effect_variant(type_id, effects), settings, RUNTIME_CONTEXT)
        return effects.settings_of_layer(type_id, settings)

    if len(json.dumps(definition).encode()) > MAX_DEFINITION_BYTES:
        raise Invalid(
            Message(
                "effect_definition_too_large",
                "A definition can be at most {most_kb} KB",
                most_kb=MAX_DEFINITION_BYTES // 1024,
            ),
            loc=_IN_BODY,
        )
    try:
        return read_description(
            definition, settings_of_layer, RUNTIME_CONTEXT, effects.hidden_settings_of
        )
    except DescriptionRefused as refused:
        raise validation_problem(
            [
                ProblemDetailError(
                    loc=[*_IN_BODY, *problem.loc],
                    msg=problem.message,
                    type=problem.kind,
                    params=as_params(problem.params),
                )
                for problem in refused.problems
            ]
        ) from None


@router.get("/effects")
async def list_effects(ledfx: LedFxDep) -> list[AnyEffect]:
    """List the effects.

    First those that come with LedFx, then the ones that people built and saved. The
    id of each works wherever a type of effect does. GET /schemas/effect/{effect_id}
    has its settings, which are the dials of a saved one, and says of a built-in one
    what it shows.
    """
    entries = ledfx.saved_effects.entries()
    used = {src for entry in entries for src in entry.pictures}
    missing = await ledfx.pictures.missing(used)
    built_in = sorted(ledfx.effects.classes().items())
    return [
        *(BuiltinEffect.of(type_id, effect) for type_id, effect in built_in),
        *(shown_saved(entry, missing) for entry in entries),
    ]


@router.get("/effect-node-types", localised=True)
async def list_effect_node_types(language: LanguageTag = ENGLISH) -> EffectNodeTypes:
    """List what a definition can be made of.

    Each type of node with its settings, and what a setting can follow in the sound.
    The answer changes only with the version of LedFx. language: as in GET /schemas.
    """
    say = await asyncio.to_thread(translator, TRANSLATIONS, language)
    types = effect_node_types()
    return types if say is None else node_types_with_texts(types, say)


@router.get("/effect-recipes", localised=True)
async def list_effect_recipes(language: LanguageTag = ENGLISH) -> list[EffectRecipe]:
    """List the ready-made effects to start from.

    They are no effect types: save a copy of a definition, changed or as it is
    (POST /effects), and lights can run that. language: as in GET
    /schemas, for the help.
    """
    say = await asyncio.to_thread(translator, TRANSLATIONS, language)
    recipes = [EffectRecipe.of(recipe) for recipe in RECIPES]
    if say is None:
        return recipes
    return [recipe_with_texts(recipe, say) for recipe in recipes]


@router.post("/effects", status=201)
async def create_effect(body: EffectBody, ledfx: LedFxDep) -> AnySavedEffect:
    """Save an effect.

    A 422 names everything that is wrong with the definition at once; in a
    formula, down to the character. A name that another effect has, a built-in
    one too, ignoring case and surrounding spaces, is a 409. A picture that LedFx
    doesn't have is no problem: missing_pictures names it.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    description = checked(body.definition, ledfx.effects)
    entry = ledfx.saved_effects.create(body.name, description)
    return shown_saved(entry, await ledfx.pictures.missing(entry.pictures))


@router.post("/effects/validate", status=204)
async def validate_effect(body: DefinitionToCheck, ledfx: LedFxDep) -> None:
    """Check a definition without saving it: 204, or a 422 as when saving."""
    checked(body.definition, ledfx.effects)


@router.get("/effects/{effect_id}")
async def get_effect(effect_id: TypeId, ledfx: LedFxDep) -> AnyEffect:
    """Get an effect.

    The definition of a saved one is as it was sent. A built-in one has none.
    """
    built_in = ledfx.effects.classes().get(effect_id)
    if built_in is not None:
        return BuiltinEffect.of(effect_id, built_in)
    entry = ledfx.saved_effects.get_or_raise(effect_id)
    return shown_saved(entry, await ledfx.pictures.missing(entry.pictures))


@router.get("/effects/{effect_id}/usage")
async def get_effect_usage(effect_id: TypeId, ledfx: LedFxDep) -> Usage:
    """Get what uses an effect, for a saved one before it is changed or deleted.

    A change reaches all of it. While a virtual or a scene uses the effect, it can't
    be deleted. Its presets are deleted with it.
    """
    return Usage.of(ledfx.saved_effects.usage(effect_id))


@router.put("/effects/{effect_id}")
async def replace_effect(
    effect_id: TypeId, body: EffectBody, ledfx: LedFxDep
) -> ChangedEffect | UnavailableEffect:
    """Change a saved effect, on every light and in every scene at once.

    What moves on a light goes on moving. A dial's id holds its value: under
    another label it keeps it, and a dial that was never turned takes the new
    default on lights and in scenes. Where a dial is gone, or a value is out of its
    new range, LedFx mends the stored settings of virtuals, scenes and presets in
    the same step, and adjusted names them.

    Refused as when saving, and 409 for a built-in effect. A definition that stays as
    it is stored is not checked again, so an effect that is not available can be
    renamed.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    stored = ledfx.saved_effects.own_or_raise(effect_id, NOT_CHANGEABLE)
    is_new = body.definition != stored.document
    change = ledfx.saved_effects.update(
        effect_id,
        name=body.name,
        description=checked(body.definition, ledfx.effects) if is_new else None,
    )
    return shown_change(change, await ledfx.pictures.missing(change.entry.pictures))


@router.delete("/effects/{effect_id}", status=204)
async def delete_effect(effect_id: TypeId, ledfx: LedFxDep) -> None:
    """Delete a saved effect, with its presets.

    409 for a built-in one, and while a light or a scene uses it. The answer says
    which.
    """
    ledfx.saved_effects.delete(effect_id)
