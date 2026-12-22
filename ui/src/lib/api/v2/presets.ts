import { m } from '$lib/paraglide/messages.js';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { Effect, PresetId, SwitchedOff, VirtualId } from '../types';

/** The settings of an effect under a name. Built in: LedFx's own, which can't be changed. */
export type Preset = Omit<components['schemas']['Preset'], 'id' | 'effect'> & {
	id: PresetId;
	/** With all settings, also those that the preset leaves at their default. */
	effect: Effect;
};

const of = (type: string) => ({ params: { path: { effect_type: type } } });
const one = (type: string, id: PresetId) => ({
	params: { path: { effect_type: type, preset_id: id } }
});
const on = (light: VirtualId) => ({ params: { path: { virtual_id: light } } });

/** The defaults first, then the user's own, then LedFx's. */
export async function getPresets(type: string): Promise<Preset[]> {
	// LedFx has its own first, and of those the defaults.
	const [defaults, ...others] = (await answer(
		v2.GET('/api/v2/effects/{effect_type}/presets', of(type))
	)) as unknown as Preset[];
	return [
		...(defaults ? [{ ...defaults, name: m.presets_default() }] : []),
		...others.filter(({ builtin }) => !builtin),
		...others.filter(({ builtin }) => builtin)
	];
}

/** Starts an effect with the settings of a preset. Gives the lights that went off by it. */
export async function applyPreset(
	light: VirtualId,
	type: string,
	id: PresetId
): Promise<SwitchedOff[]> {
	const { switched_off } = await answer(
		v2.POST('/api/v2/virtuals/{virtual_id}/apply-preset', {
			...on(light),
			body: { type, preset_id: id }
		})
	);
	return switched_off as SwitchedOff[];
}

/**
 * Saves the settings a light has now. The user's preset of that name, if there is one, gets them
 * instead of a new one.
 */
export async function savePreset(light: VirtualId, name: string): Promise<Preset> {
	return (await answer(
		v2.POST('/api/v2/virtuals/{virtual_id}/save-preset', { ...on(light), body: { name } })
	)) as unknown as Preset;
}

export async function renamePreset(type: string, id: PresetId, name: string): Promise<void> {
	await answer(
		v2.PATCH('/api/v2/effects/{effect_type}/presets/{preset_id}', {
			...one(type, id),
			body: { name }
		})
	);
}

export async function removePreset(type: string, id: PresetId): Promise<void> {
	await answer(v2.DELETE('/api/v2/effects/{effect_type}/presets/{preset_id}', one(type, id)));
}
