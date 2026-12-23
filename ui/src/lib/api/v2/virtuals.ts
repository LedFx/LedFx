// Creating and removing lights. Several at once are all made or none: LedFx makes one for each request.
import { m } from '$lib/paraglide/messages.js';
import { ApiError, messageOf } from '../errors';
import { answer, v2 } from '../http';
import { inWords, withStop } from '../../text';
import type { Segment, Settings, VirtualId } from '../types';

export interface NewLight {
	/** With its name. */
	config: Settings;
	segments: Segment[];
}

async function create(body: NewLight): Promise<VirtualId> {
	const virtual = await answer(v2.POST('/api/v2/virtuals', { body: body as never }));
	return virtual.id as VirtualId;
}

export const addVirtual = (name: string, segments: Segment[], config: Settings = {}) =>
	create({ config: { ...config, name }, segments });

export async function removeVirtual(virtual_id: VirtualId): Promise<void> {
	await answer(v2.DELETE('/api/v2/virtuals/{virtual_id}', { params: { path: { virtual_id } } }));
}

export async function addVirtuals(lights: NewLight[]): Promise<VirtualId[]> {
	const made: VirtualId[] = [];
	try {
		for (const light of lights) made.push(await create(light));
	} catch (error) {
		const left: string[] = [];
		for (const [at, id] of made.entries()) {
			try {
				await removeVirtual(id);
			} catch {
				left.push(m.shared_quoted({ name: String(lights[at]!.config.name) }));
			}
		}
		if (left.length === 0) throw error;
		const status = error instanceof ApiError ? error.status : 0;
		const why = withStop(messageOf(error));
		const message = m.split_lights_left({ error: why, names: inWords(left) });
		throw new ApiError(status, message);
	}
	return made;
}
