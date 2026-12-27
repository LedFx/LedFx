// The parts of an effect that shows others: those that it runs itself, such as the mask of a Blender,
// and what a light shows that one of its settings names, as Radial has.
import type { Effect, Place, Virtual, VirtualId } from './api/types';
import { isReal } from './on-screen';
import type { Field } from './schema/fields';
import type { LedFx } from './state/ledfx.svelte';

export interface Part {
	key: string;
	label: string;
	help?: string;
	/** The effect runs it itself. If not, it is what another light shows. */
	isOwn: boolean;
	/** The light that it runs on. */
	light: Virtual;
	place: Place;
	effect: Effect | null;
	/** What changes in the part shows on LEDs too. */
	hasLeds: boolean;
	/** The names of the other lights that show it. */
	alsoIn: string[];
}

export const takesLight = (field: Field) =>
	field.kind === 'reference' && field.source === 'virtuals';

type Known = Pick<LedFx, 'virtuals' | 'devicesOf' | 'effectFields' | 'effectType'>;

/** The lights that this effect shows, or one that it runs itself. */
function lightsIn(ledfx: Pick<LedFx, 'effectFields'>, { type, config, parts }: Effect): unknown[] {
	const named = ledfx
		.effectFields(type)
		.filter(takesLight)
		.map(({ key }) => config[key]);
	const own = Object.values(parts ?? {}).filter((part) => !!part);
	return [...named, ...own.flatMap((part) => lightsIn(ledfx, part))];
}

/** The parts that the effect of this light runs itself. */
export function ownParts(ledfx: Pick<LedFx, 'effectType'>, light: Virtual): Part[] {
	const { effect } = light;
	const parts = (effect && ledfx.effectType(effect.type)?.parts) ?? [];
	return parts.map((part) => ({
		...part,
		isOwn: true,
		light,
		place: { light: light.id, part: part.key },
		effect: effect?.parts?.[part.key] ?? null,
		hasLeds: false,
		alsoIn: []
	}));
}

/** What the light shows that a setting names. Undefined for any other setting, and while it names none. */
export function partFrom(ledfx: Known, of: Virtual, field: Field, id: unknown): Part | undefined {
	const light = takesLight(field) && ledfx.virtuals.find((each) => each.id === id);
	if (!light || light.id === of.id) return undefined;
	const { key, label } = field;
	return {
		key,
		label,
		isOwn: false,
		light,
		place: { light: light.id },
		effect: light.effect,
		hasLeds: ledfx.devicesOf(light).some(isReal),
		alsoIn: shownIn(ledfx, light.id)
			.filter((each) => each.id !== of.id && each.id !== light.id)
			.map(({ name }) => name)
	};
}
const shownIn = (ledfx: Known, id: VirtualId) =>
	ledfx.virtuals.filter(({ effect }) => effect && lightsIn(ledfx, effect).includes(id));

/** The part of this name, whichever of the two it is. */
export function partOf(ledfx: Known, light: Virtual, key: string): Part | undefined {
	const { effect } = light;
	if (!effect) return undefined;
	const field = ledfx.effectFields(effect.type).find((each) => each.key === key);
	return (
		ownParts(ledfx, light).find((part) => part.key === key) ??
		(field && partFrom(ledfx, light, field, effect.config[key]))
	);
}

/** The light that an effect shows. null: none is chosen. Undefined: it shows none. */
export function lightShownBy(ledfx: Known, { type, config }: Effect): Virtual | null | undefined {
	const field = ledfx.effectFields(type).find(takesLight);
	return field && (ledfx.virtuals.find(({ id }) => id === config[field.key]) ?? null);
}
