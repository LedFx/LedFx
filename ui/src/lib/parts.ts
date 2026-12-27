// The parts of an effect that shows other lights, such as the mask of a Blender. Only this file knows
// where a part comes from. Everybody else shows and changes it as the light that it gives.
import type { Virtual, VirtualId } from './api/types';
import { rowsOf } from './layout/layout';
import { isReal } from './on-screen';
import type { Field } from './schema/fields';
import type { LedFx } from './state/ledfx.svelte';
import { freeName } from './text';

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

/** The lights whose effect shows this one. */
const shownIn = (ledfx: Pick<LedFx, 'virtuals' | 'effectFields'>, id: VirtualId) =>
	ledfx.virtuals.filter(
		({ effect }) =>
			!!effect &&
			ledfx
				.effectFields(effect.type)
				.some((each) => takesLight(each) && effect.config[each.key] === id)
	);

/** Undefined for any other setting, and as long as it names no light. */
export function partOf(
	ledfx: Pick<LedFx, 'virtuals' | 'virtual' | 'devicesOf' | 'effectFields'>,
	of: Virtual,
	field: Field,
	id: unknown = of.effect?.config[field.key]
): Part | undefined {
	const light = takesLight(field) && ledfx.virtuals.find((each) => each.id === id);
	if (!light || light.id === of.id) return undefined;
	return {
		key: field.key,
		label: field.label,
		light,
		hasLeds: ledfx.devicesOf(light).some(isReal),
		alsoIn: shownIn(ledfx, light.id)
			.filter((each) => each.id !== of.id && each.id !== light.id)
			.map(({ name }) => name)
	};
}

/**
 * Makes a light without LEDs for a setting that has none, as large as the light that shows it.
 * LedFx knows it as a helper by its icon and the end of its name. One that a setting has left behind
 * is used again.
 */
export async function makePart(
	ledfx: Pick<LedFx, 'api' | 'virtuals' | 'effectFields' | 'namesOfLights'>,
	of: Virtual,
	{ key, madeForItIcon }: Field
): Promise<VirtualId> {
	const role = `-${key}`;
	const left = ledfx.virtuals.filter(
		(each) => each.blender_helper && each.device_id && !shownIn(ledfx, each.id).length
	);
	const taken = ledfx.namesOfLights
		.filter((name) => name.endsWith(role) && !left.some((each) => each.name === name))
		.map((name) => name.slice(0, -role.length));
	const name = freeName(of.name, taken) + role;
	const size = { pixel_count: of.pixel_count };

	const again = left.find((each) => each.name === name);
	if (again) await ledfx.api.updateDevice(again.device_id!, size);
	const made =
		!again && (await ledfx.api.addDevice('dummy', { name, icon_name: madeForItIcon, ...size }));
	const id = made ? made.light! : again!.id;
	await ledfx.api.updateVirtual(id, { config: { rows: rowsOf(of) } });
	return id;
}
