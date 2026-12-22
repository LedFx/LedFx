// Colours and gradients that have a name. A setting of an effect can hold the id of one in place of
// a colour: the light then follows it when it changes.
import { renaming } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { SceneId, VirtualId } from '../types';

/** A gradient has the same fields. */
type Entry = components['schemas']['Color'];
/** A saved colour or gradient, as CSS. Built in: LedFx's own, which can't be changed. */
export type Swatch = Omit<Entry, 'value'> & { css: string };

export interface Palette {
	colors: Swatch[];
	gradients: Swatch[];
}
export type SwatchKind = keyof Palette;

const swatchOf = ({ value, ...entry }: Entry): Swatch => ({ ...entry, css: value });

export async function getPalette(): Promise<Palette> {
	const [colors, gradients] = await Promise.all([
		answer(v2.GET('/api/v2/colors')),
		answer(v2.GET('/api/v2/gradients'))
	]);
	return { colors: ownFirst(colors), gradients: ownFirst(gradients) };
}

const ownFirst = (entries: Entry[]) =>
	entries.map(swatchOf).toSorted((a, b) => Number(a.builtin) - Number(b.builtin));

export async function addSwatch(kind: SwatchKind, name: string, css: string): Promise<Swatch> {
	const body = { name, value: css };
	return swatchOf(
		await (kind === 'colors'
			? answer(v2.POST('/api/v2/colors', { body }))
			: answer(v2.POST('/api/v2/gradients', { body })))
	);
}

/** A new look shows at once on every light that follows it. */
export async function updateSwatch(
	kind: SwatchKind,
	id: string,
	{ name, css }: Partial<Pick<Swatch, 'name' | 'css'>>
): Promise<Swatch> {
	const body = { name, value: css };
	const saved =
		kind === 'colors'
			? answer(v2.PATCH('/api/v2/colors/{color_id}', { params: { path: { color_id: id } }, body }))
			: answer(
					v2.PATCH('/api/v2/gradients/{gradient_id}', {
						params: { path: { gradient_id: id } },
						body
					})
				);
	return swatchOf(await renaming({ value: 'css' }, saved));
}

/** What follows a colour or gradient. None of it lets it be removed. */
export interface SwatchUse {
	/** Those that are off count too. */
	lights: VirtualId[];
	scenes: SceneId[];
	/** Of the user. */
	presets: { effect: string; name: string }[];
	/** Saved effects that draw with it, by their type. */
	effects: string[];
}

export async function getSwatchUse(kind: SwatchKind, id: string): Promise<SwatchUse> {
	const { virtual_ids, scene_ids, presets, definition_ids } = await (kind === 'colors'
		? answer(v2.GET('/api/v2/colors/{color_id}/usage', { params: { path: { color_id: id } } }))
		: answer(
				v2.GET('/api/v2/gradients/{gradient_id}/usage', { params: { path: { gradient_id: id } } })
			));
	return {
		lights: virtual_ids as VirtualId[],
		scenes: scene_ids as SceneId[],
		effects: definition_ids,
		presets: await Promise.all(
			presets.map(async ({ effect_type: effect, preset_id }) => {
				const path = { effect_type: effect, preset_id };
				const one = v2.GET('/api/v2/effects/{effect_type}/presets/{preset_id}', { params: { path } });
				return { effect, name: (await answer(one)).name };
			})
		)
	};
}

/** Refused while a light, a scene or a preset uses it. */
export async function removeSwatch(kind: SwatchKind, id: string): Promise<void> {
	await (kind === 'colors'
		? answer(v2.DELETE('/api/v2/colors/{color_id}', { params: { path: { color_id: id } } }))
		: answer(
				v2.DELETE('/api/v2/gradients/{gradient_id}', { params: { path: { gradient_id: id } } })
			));
}
