// The effects that another effect runs itself, such as the mask of a Blender.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { SwitchedOff, VirtualId } from '../types';

const at = (light: VirtualId, part: string) => ({ params: { path: { virtual_id: light, part } } });

/** Starts it with its defaults, in the place of what was there. No light goes off by it. */
export async function startPart(
	light: VirtualId,
	part: string,
	type: string
): Promise<SwitchedOff[]> {
	const body = { type } as components['schemas']['EffectPartBody'];
	await answer(
		v2.PUT('/api/v2/virtuals/{virtual_id}/effect/parts/{part}', { ...at(light, part), body })
	);
	return [];
}

export async function updatePart(
	light: VirtualId,
	part: string,
	body: { type: string; config: never }
): Promise<void> {
	await answer(
		v2.PATCH('/api/v2/virtuals/{virtual_id}/effect/parts/{part}', { ...at(light, part), body })
	);
}
