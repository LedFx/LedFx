// The parts of an effect that shows other lights, such as the mask of a Blender. Only this file knows
// where a part comes from. Everybody else shows and changes it as the light that it gives.
import type { Virtual } from './api/types';
import { isReal } from './on-screen';
import type { Field } from './schema/fields';
import type { LedFx } from './state/ledfx.svelte';

export interface Part {
	key: string;
	label: string;
	light: Virtual;
	/** What changes in the part shows on LEDs too. */
	hasLeds: boolean;
	/** The names of the other lights that show it. */
	alsoIn: string[];
}

export const takesLight = (field: Field) =>
	field.kind === 'reference' && field.source === 'virtuals';

/** Undefined for any other setting, and as long as it names no light. */
export function partOf(
	ledfx: Pick<LedFx, 'virtuals' | 'virtual' | 'devicesOf' | 'effectFields'>,
	of: Virtual,
	field: Field,
	id: unknown = of.effect?.config[field.key]
): Part | undefined {
	const light = takesLight(field) && ledfx.virtuals.find((each) => each.id === id);
	if (!light || light.id === of.id) return undefined;
	const shows = ({ effect }: Virtual) =>
		!!effect &&
		ledfx
			.effectFields(effect.type)
			.some((each) => takesLight(each) && effect.config[each.key] === id);
	return {
		key: field.key,
		label: field.label,
		light,
		hasLeds: ledfx.devicesOf(light).some(isReal),
		alsoIn: ledfx.virtuals
			.filter((each) => each.id !== of.id && each.id !== id && shows(each))
			.map(({ name }) => name)
	};
}
