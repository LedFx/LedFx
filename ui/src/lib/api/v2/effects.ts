// The effects that people build. A saved one is an effect type, with its id for the type.
import type { components } from '../generated/v2';
import { answer, inPageLanguage, v2 } from '../http';
import type { SceneId, VirtualId } from '../types';

type Schemas = components['schemas'];

/** One that isn't available can't run on a light, and problems says why. */
export type SavedEffect = Schemas['SavedEffect'] | Schemas['UnavailableEffect'];
export type EffectRecipe = Schemas['EffectRecipe'];
/** What to save: a saved effect's or a recipe's. */
export type Definition = SavedEffect['definition'];

const at = (id: string) => ({ params: { path: { effect_id: id } } });

/** Without those that come with LedFx, whose settings getEffects knows. */
export const getSavedEffects = async (): Promise<SavedEffect[]> =>
	(await answer(v2.GET('/api/v2/effects'))).filter((effect) => !effect.builtin);

// A definition goes back as LedFx gave it, whose type is that of an answer.
const body = (name: string, definition: Definition) => ({ name, definition: definition as never });

export async function addSavedEffect(name: string, definition: Definition): Promise<string> {
	const saved = v2.POST('/api/v2/effects', { body: body(name, definition) });
	return (await answer(saved)).id;
}

/** Everywhere it is used. LedFx takes the whole effect, and leaves a definition that stays unchecked. */
export async function changeSavedEffect(
	{ id, name, definition }: SavedEffect,
	changes: { name: string } | { definition: object }
): Promise<void> {
	const next = { name, definition, ...changes };
	await answer(
		v2.PUT('/api/v2/effects/{effect_id}', {
			...at(id),
			body: body(next.name, next.definition as Definition)
		})
	);
}

/** Its presets go with it. Refused while a light or a scene uses it. */
export async function removeSavedEffect(id: string): Promise<void> {
	await answer(v2.DELETE('/api/v2/effects/{effect_id}', at(id)));
}

/** What keeps a saved effect from being removed. */
export async function getSavedEffectUse(id: string) {
	const { virtual_ids, scene_ids } = await answer(
		v2.GET('/api/v2/effects/{effect_id}/usage', at(id))
	);
	return { lights: virtual_ids as VirtualId[], scenes: scene_ids as SceneId[] };
}

export const getEffectRecipes = (): Promise<EffectRecipe[]> =>
	answer(v2.GET('/api/v2/effect-recipes', { params: { query: inPageLanguage() } }));

/** What a definition can be made of. It changes only with the version of LedFx. */
export async function getEffectNodes() {
	const { nodes, sources } = await answer(
		v2.GET('/api/v2/effect-node-types', { params: { query: inPageLanguage() } })
	);
	const types = nodes
		.filter(({ type }) => type !== 'effect') // the editor can't show one yet (#3911)
		.map(({ type, ...node }) => ({ id: type, ...node }));
	return {
		/** A layer's picture, or its mask. */
		types: types.filter(({ inputs }) => inputs.length === 0),
		/** The one that lays a layer on those below. */
		mixing: types.find(({ inputs }) => inputs.length > 0)!,
		/** What a setting can follow in the sound. */
		signals: sources.map(({ rise_ms: riseMs, fall_ms: fallMs, ...source }) => ({
			...source,
			riseMs,
			fallMs
		}))
	};
}
