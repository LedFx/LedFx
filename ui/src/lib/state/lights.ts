import { api } from '$lib/api/client';
import { isGone } from '$lib/api/errors';
import type { Notice } from '$lib/api/notices';
import type { Device, System, Virtual } from '$lib/api/types';

/** The lights, their devices and LedFx itself. They go together: a light is drawn with its device. */
export interface Lights {
	virtuals: Virtual[];
	devices: Device[];
	system: System | undefined;
}

/** Of more than these, LedFx is asked for the whole list: that is less work than one by one. */
const FEW = 4;

/** What these notices name is read again. Without notices, or when one tells too little: everything. */
export async function readLights(known: Lights, notices: Notice[] | null): Promise<Lights> {
	const named = notices && namedBy(notices, known);
	if (!named) return readAll();
	try {
		const [virtuals, devices, system] = await Promise.all([
			readAgain(known.virtuals, named.virtuals, api.virtual, api.virtuals),
			readAgain(known.devices, named.devices, api.device, api.devices),
			named.system ? api.system() : known.system
		]);
		return { virtuals, devices, system };
	} catch (error) {
		if (isGone(error)) return readAll(); // removed since the notice
		throw error;
	}
}

async function readAll(): Promise<Lights> {
	const [virtuals, devices, system] = await Promise.all([
		api.virtuals(),
		api.devices(),
		api.system()
	]);
	return { virtuals, devices, system };
}

/** Nothing when something was added or removed: a light and its device then come or go together. */
function namedBy(notices: Notice[], { virtuals, devices }: Lights) {
	const named = {
		virtuals: new Set<Virtual['id']>(),
		devices: new Set<Device['id']>(),
		system: false
	};
	for (const { resource, id, change } of notices) {
		if (resource === 'system') {
			named.system = true;
			continue;
		}
		if (id === null || change === 'removed') return undefined;
		if (resource === 'preset') {
			// A light says which preset it matches, and LedFx has no notice of its own for that.
			for (const light of virtuals) if (runs(light, id)) named.virtuals.add(light.id);
			continue;
		}
		const light = resource === 'virtual' && virtuals.find((each) => each.id === id);
		const device = resource === 'device' && devices.find((each) => each.id === id);
		if (light) named.virtuals.add(light.id);
		else if (device) named.devices.add(device.id);
		else return undefined;
	}
	return named;
}

/** Whether the light runs this type of effect, itself or as a part of its effect. */
const runs = ({ effect }: Virtual, type: string) =>
	[effect, ...Object.values(effect?.parts ?? {})].some((each) => each?.type === type);

/** The list with these read again. The others stay the same objects, so nothing draws them anew. */
async function readAgain<Item extends { id: string }>(
	known: Item[],
	ids: Set<Item['id']>,
	one: (id: Item['id']) => Promise<Item>,
	all: () => Promise<Item[]>
): Promise<Item[]> {
	if (ids.size === 0) return known;
	if (ids.size > FEW) return all();
	const read = await Promise.all([...ids].map(one));
	return known.map((item) => read.find(({ id }) => id === item.id) ?? item);
}
