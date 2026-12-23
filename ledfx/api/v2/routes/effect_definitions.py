"""v2: the effects that people build and save."""

import asyncio
import json
from collections.abc import Mapping

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.message import as_params
from ledfx.api.v2.core.problem import ProblemDetailError, validation_problem
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.effect_definitions import (
    AnyEffectDefinition,
    ChangedEffectDefinition,
    DefinitionToCheck,
    EffectDefinitionBody,
    EffectRecipe,
    UnavailableEffectDefinition,
    shown_change,
    shown_definition,
)
from ledfx.api.v2.models.effect_node_types import EffectNodeTypes, effect_node_types
from ledfx.api.v2.models.ids import SavedEffectIdParam
from ledfx.api.v2.models.schema_texts import (
    node_types_with_texts,
    recipe_with_texts,
    translator,
)
from ledfx.api.v2.models.translations import LanguageTag
from ledfx.api.v2.models.usage import Usage
from ledfx.configuration.fields import RUNTIME_CONTEXT
from ledfx.effect_builder.description import (
    Description,
    DescriptionRefused,
    read_description,
)
from ledfx.effect_builder.recipes import RECIPES
from ledfx.errors import Invalid, ensure_writable
from ledfx.messages import Message
from ledfx.translations import ENGLISH, TRANSLATIONS

router = Router(tag="effects")

MAX_DEFINITION_BYTES = 64 * 1024
_IN_BODY = ("body", "definition")


def checked(definition: Mapping[str, object]) -> Description:
    """A definition from a request. All that is wrong with it is one 422."""
    if len(json.dumps(definition).encode()) > MAX_DEFINITION_BYTES:
        raise Invalid(
            Message(
                "effect_definition_too_large",
                "A definition can take {most_kb} KB at most",
                most_kb=MAX_DEFINITION_BYTES // 1024,
            ),
            loc=_IN_BODY,
        )
    try:
        return read_description(definition, RUNTIME_CONTEXT)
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


@router.get("/effect-definitions")
async def list_effect_definitions(ledfx: LedFxDep) -> list[AnyEffectDefinition]:
    """List the effects that people built and saved.

    Each is an effect type too: its id works wherever a type does, and its dials
    are its settings (GET /schemas/effect/{effect_id}).
    """
    entries = ledfx.saved_effects.entries()
    used = {src for entry in entries for src in entry.pictures}
    missing = await ledfx.pictures.missing(used)
    return [shown_definition(entry, missing) for entry in entries]


@router.get("/effect-nodes", localised=True)
async def list_effect_nodes(language: LanguageTag = ENGLISH) -> EffectNodeTypes:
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
    (POST /effect-definitions), and lights can run that. language: as in GET
    /schemas, for the help.
    """
    say = await asyncio.to_thread(translator, TRANSLATIONS, language)
    recipes = [EffectRecipe.of(recipe) for recipe in RECIPES]
    if say is None:
        return recipes
    return [recipe_with_texts(recipe, say) for recipe in recipes]


@router.post("/effect-definitions", status=201)
async def create_effect_definition(
    body: EffectDefinitionBody, ledfx: LedFxDep
) -> AnyEffectDefinition:
    """Save an effect.

    A 422 names everything that is wrong with the definition at once; in a
    formula, down to the character. A name that another effect has, a built-in
    one too, ignoring case and surrounding spaces, is a 409. A picture that LedFx
    doesn't have is no problem: missing_pictures names it.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    description = checked(body.definition)
    entry = ledfx.saved_effects.create(body.name, description)
    return shown_definition(entry, await ledfx.pictures.missing(entry.pictures))


@router.post("/effect-definitions/validate", status=204)
async def validate_effect_definition(body: DefinitionToCheck) -> None:
    """Check a definition without saving it: 204, or a 422 as when saving."""
    checked(body.definition)


@router.get("/effect-definitions/{effect_id}")
async def get_effect_definition(
    effect_id: SavedEffectIdParam, ledfx: LedFxDep
) -> AnyEffectDefinition:
    """Get a saved effect. Its definition is as it was sent."""
    entry = ledfx.saved_effects.get_or_raise(effect_id)
    return shown_definition(entry, await ledfx.pictures.missing(entry.pictures))


@router.get("/effect-definitions/{effect_id}/usage")
async def get_effect_definition_usage(
    effect_id: SavedEffectIdParam, ledfx: LedFxDep
) -> Usage:
    """Get what uses a saved effect, before it is changed or deleted.

    A change reaches all of it. While a virtual or a scene uses the effect, it can't
    be deleted. Its presets are deleted with it.
    """
    return Usage.of(ledfx.saved_effects.usage(effect_id))


@router.put("/effect-definitions/{effect_id}")
async def replace_effect_definition(
    effect_id: SavedEffectIdParam, body: EffectDefinitionBody, ledfx: LedFxDep
) -> ChangedEffectDefinition | UnavailableEffectDefinition:
    """Change a saved effect, on every light and in every scene at once.

    What moves on a light goes on moving. A dial's id holds its value: under
    another label it keeps it, and a dial that was never turned takes the new
    default on lights and in scenes. Where a dial is gone, or a value is out of its
    new range, LedFx mends the stored settings of virtuals, scenes and presets in
    the same step, and adjusted names them.

    Refused as when saving. A definition that stays as it is stored is not checked
    again, so an effect that is not available can be renamed.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    stored = ledfx.saved_effects.get_or_raise(effect_id)
    is_new = body.definition != stored.document
    change = ledfx.saved_effects.update(
        effect_id,
        name=body.name,
        description=checked(body.definition) if is_new else None,
    )
    return shown_change(change, await ledfx.pictures.missing(change.entry.pictures))


@router.delete("/effect-definitions/{effect_id}", status=204)
async def delete_effect_definition(
    effect_id: SavedEffectIdParam, ledfx: LedFxDep
) -> None:
    """Delete a saved effect, with its presets.

    409 while a light or a scene uses it. The answer says which.
    """
    ledfx.saved_effects.delete(effect_id)
