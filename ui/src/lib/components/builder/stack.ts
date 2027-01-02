// The plain logic of the builder's components, apart from their markup.
import {
	EFFECT,
	LAYER_DEFAULTS,
	type Follow,
	type Layer,
	type Param,
	type Place
} from '$lib/builder/look';
import type { Signal } from '$lib/builder/signals';
import { parseFields, type Field } from '$lib/schema/fields';
import { toShown, withUnit } from '$lib/schema/percent';
import { m } from '$lib/paraglide/messages.js';
import type { NodeType } from './types';

type EffectName = (type: string) => string;

/** What a layer shows, in words: one of LedFx's effects, or a type of layer. */
export const typeName = (
	{ type, effect }: Layer,
	types: readonly NodeType[],
	effectName: EffectName
): string =>
	effect ? effectName(effect.type) : (types.find(({ id }) => id === type)?.name ?? m.stack_layer());

/** A name for each layer: its own or that of what it shows, numbered from the bottom when several share it. */
export function layerNames(
	layers: readonly Layer[],
	types: readonly NodeType[],
	effectName: EffectName
): Map<string, string> {
	const count = new Map<string, number>();
	const names = layers.toReversed().map((layer) => {
		const { key } = layer;
		const name = layer.name || typeName(layer, types, effectName);
		const nth = (count.get(name) ?? 0) + 1;
		count.set(name, nth);
		return [key, nth > 1 ? m.stack_layer_numbered({ name, number: nth }) : name] as const;
	});
	return new Map(names.reverse());
}

/** A setting of a layer, of its mask, or of how it mixes with what is below. */
export interface Setting {
	/** Only for telling them apart. */
	id: string;
	layer: Layer;
	place: Place;
	field: Field;
	/** What a light calls it, if that is not its own name. */
	label?: string;
}

export interface NodeTypes {
	types: readonly NodeType[];
	masks: readonly NodeType[];
	mixing: NodeType;
}

/** fieldsOf: the settings of an effect of LedFx, by its type. */
export function settingsOf(
	layer: Layer,
	{ types, masks, mixing }: NodeTypes,
	fieldsOf: (effect: string) => Field[]
): Setting[] {
	const { key } = layer;
	const schemas: Record<Place['part'], unknown> = {
		params: types.find(({ id }) => id === layer.type)?.schema,
		layer: mixing.schema,
		mask: masks.find(({ id }) => id === layer.mask?.type)?.schema
	};
	return Object.entries(schemas).flatMap(([part, schema]) => {
		const own = (schema ? parseFields(schema, { hidden: [EFFECT] }) : []).map((field) => ({
			id: `${key}.${part}.${field.key}`,
			layer,
			place: { key, part, name: field.key } as Place,
			field
		}));
		const shows =
			part === 'params' ? layer.effect : part === 'mask' ? layer.mask?.effect : undefined;
		const ofEffect = (shows ? fieldsOf(shows.type) : []).map((field) => ({
			id: `${key}.${part}.${EFFECT}.${field.key}`,
			layer,
			place: { key, part, name: EFFECT, setting: field.key } as Place,
			field
		}));
		return [...own, ...ofEffect];
	});
}

/** LedFx's limits. */
export const MOST_DIALS = 24;
const LONGEST_LABEL = 64;

/**
 * A setting's name after that of its layer, which is cut in the middle when it is too long: a number is
 * at its end.
 */
export function labelWithLayer(setting: string, layer: string, isOfMask = false): string {
	const label = (name: string) =>
		isOfMask
			? m.stack_label_with_mask({ setting, layer: name })
			: m.stack_label_with_layer({ setting, layer: name });
	const letters = [...layer];
	const room = LONGEST_LABEL - label('').length;
	if (letters.length <= room) return label(layer);
	const end = letters.slice(-8);
	return label([...letters.slice(0, Math.max(0, room - 9)), '…', ...end].join(''));
}

/** The place for the row that was at `from` and whose middle is now at `y`. */
export function dropIndex(middles: readonly number[], from: number, y: number): number {
	return middles.filter((middle, at) => at !== from && y > middle).length;
}

export const tidy = (value: number) => String(Number(value.toPrecision(3)));

type Named = Pick<Signal, 'id' | 'name'>;

export const signalName = (id: string, signals: readonly Named[]) =>
	signals.find((signal) => signal.id === id)?.name ?? id;

export function followSentence(
	{ follow, from, to }: Follow,
	signals: readonly Named[],
	percentOf?: number
): string {
	const end = (value: number) => withUnit(tidy(toShown(value, percentOf)), percentOf);
	return m.stack_follows({ signal: signalName(follow, signals), from: end(from), to: end(to) });
}

/** The settings of how a layer mixes, by the names of the layer node's schema. */
export const mixOf = ({ mode, opacity, invertMask, maskCutoff, hidden }: Layer) => ({
	mode: mode ?? LAYER_DEFAULTS.mode,
	opacity: opacity ?? LAYER_DEFAULTS.opacity,
	invert_mask: invertMask ?? LAYER_DEFAULTS.invertMask,
	mask_cutoff: maskCutoff ?? LAYER_DEFAULTS.maskCutoff,
	hidden: hidden ?? LAYER_DEFAULTS.hidden
});

/** A setting as the look has it. undefined: left to LedFx. */
export function valueAt(
	layer: Layer,
	part: Place['part'],
	name: string,
	setting?: string
): Param | undefined {
	if (part === 'layer') return mixOf(layer)[name as keyof ReturnType<typeof mixOf>];
	const shows = part === 'mask' ? layer.mask : layer;
	if (setting !== undefined) return shows?.effect?.config?.[setting] as Param | undefined;
	return shows?.params[name];
}
