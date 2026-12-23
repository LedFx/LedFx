// Colours and gradients that have a name. A setting of an effect can hold the id of one in place of
// a colour: the light then follows it when it changes.
import { renaming } from '../errors';
import type { components } from '../generated/v2';
import { answer, textOf, v2 } from '../http';
import { useOf, type Use } from './usage';

/** A gradient has the same fields. */
type Entry = components['schemas']['Color'];
/** A saved colour or gradient, as CSS. Built in: LedFx's own, which can't be changed. */
export type Swatch = Omit<Entry, 'value'> & {
	css: string;
	/** Its name to show. That of LedFx's own colours is in the language of the page, unlike `name`. */
	label: string;
};

export interface Palette {
	colors: Swatch[];
	gradients: Swatch[];
}
export type SwatchKind = keyof Palette;

const swatchOf = ({ value, ...entry }: Entry): Swatch => ({
	...entry,
	css: value,
	label: entry.name
});

export async function getPalette(): Promise<Palette> {
	const [colors, gradients] = await Promise.all([
		answer(v2.GET('/api/v2/colors')).then((all) => Promise.all(all.map(swatchOf).map(labelled))),
		answer(v2.GET('/api/v2/gradients')).then((all) => all.map(swatchOf))
	]);
	return { colors: ownFirst(colors), gradients: ownFirst(gradients) };
}

/** LedFx's own colours have a name in each language, by their English one. */
async function labelled(color: Swatch): Promise<Swatch> {
	if (!color.builtin) return color;
	const key = `color_name_${color.name.replace(/[^a-z0-9]+/g, '_')}`;
	return { ...color, label: (await textOf(key)) ?? color.name };
}

const ownFirst = (swatches: Swatch[]) =>
	swatches.toSorted((a, b) => Number(a.builtin) - Number(b.builtin));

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
export async function getSwatchUse(kind: SwatchKind, id: string): Promise<Use> {
	return useOf(
		await (kind === 'colors'
			? answer(v2.GET('/api/v2/colors/{color_id}/usage', { params: { path: { color_id: id } } }))
			: answer(
					v2.GET('/api/v2/gradients/{gradient_id}/usage', { params: { path: { gradient_id: id } } })
				))
	);
}

/** Refused while a light, a scene or a preset uses it. */
export async function removeSwatch(kind: SwatchKind, id: string): Promise<void> {
	await (kind === 'colors'
		? answer(v2.DELETE('/api/v2/colors/{color_id}', { params: { path: { color_id: id } } }))
		: answer(
				v2.DELETE('/api/v2/gradients/{gradient_id}', { params: { path: { gradient_id: id } } })
			));
}
