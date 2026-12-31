// The bridges and servers that devices are behind. LedFx reaches such a device through its hub, which
// has the address and the login.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, HubId, Settings } from '../types';
import type { Trouble } from './integrations';
import type { HubTypeId } from './schemas';

type Shown = components['schemas']['Hub'];

export interface Hub {
	id: HubId;
	type: HubTypeId;
	name: string;
	/** Empty when an older LedFx stored none that can be used. */
	address: string;
	/** What PATCH takes. */
	config: Settings;
	/** Without it and without trouble LedFx is still connecting. */
	online: boolean;
	trouble?: Trouble;
	/** It doesn't know LedFx, or no longer. */
	needsPairing: boolean;
}

/** An entertainment area of a bridge, or a device of a server. */
export interface Behind {
	/** The same when others come or go. */
	key: string;
	name: string;
	/** The lights in an area. Null for a device. */
	lights: number | null;
	leds: number;
	/** LedFx's device for it. */
	id: DeviceId | null;
	/** Another app uses it now, which keeps LedFx out. */
	isTaken: boolean;
	/** What to add it with. Without it LedFx can't, and says why. */
	device?: { name: string; type: string; hub: HubId; config: Settings };
	whyNot?: string;
}

const at = (id: HubId) => ({ params: { path: { hub_id: id } } });

const read = ({ id, type, name, address, port, online, trouble, needs_pairing }: Shown): Hub => ({
	id: id as HubId,
	type,
	name,
	address,
	config: { name, address, port },
	online,
	trouble: trouble ?? undefined,
	needsPairing: needs_pairing
});

export async function getHubs(): Promise<Hub[]> {
	return (await answer(v2.GET('/api/v2/hubs'))).map(read);
}

/** For a type that needs no pairing. One that doesn't answer is added too. */
export async function addHub(type: HubTypeId, config: Settings): Promise<HubId> {
	// LedFx picks a name when there is none. It takes no empty one.
	const body = {
		type,
		...config,
		name: config.name || undefined
	} as components['schemas']['HubCreate'];
	return (await answer(v2.POST('/api/v2/hubs', { body }))).id as HubId;
}

export async function updateHub(id: HubId, changes: Settings): Promise<void> {
	await answer(v2.PATCH('/api/v2/hubs/{hub_id}', { ...at(id), body: changes }));
}

/** With its devices, and the login that LedFx has for it. */
export async function removeHub(id: HubId): Promise<void> {
	const params = { path: { hub_id: id }, query: { with_devices: true } };
	await answer(v2.DELETE('/api/v2/hubs/{hub_id}', { params }));
}

/** LedFx asks the hub each time, which can take some seconds. */
export async function getBehind(id: HubId): Promise<Behind[]> {
	const behind = await answer(v2.GET('/api/v2/hubs/{hub_id}/available-devices', at(id)));
	return behind.map((each) => ({
		key: each.key,
		name: each.name,
		lights: each.light_count,
		leds: each.led_count,
		id: each.device_id as DeviceId | null,
		isTaken: each.used_by_another_app ?? false,
		device: each.add
			? {
					name: each.name,
					type: each.add.type,
					hub: each.add.hub_id as HubId,
					config: each.add.config
				}
			: undefined,
		whyNot: each.cannot_add ?? undefined
	}));
}
