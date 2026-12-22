import type { components, paths } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, PatternPart, Settings, VirtualId } from '../types';
import type { Trouble } from './integrations';
import { runJob, type Found } from './jobs';
import { loaded, type NotLoaded } from './not-loaded';

type Shown = components['schemas']['Device_dummy'];

export interface Device {
	id: DeviceId;
	name: string;
	type: string;
	/** LedFx knows its type and can use its settings. If not, it can only be removed. */
	isLoaded: boolean;
	/** False once LedFx failed to reach it. It only tries while a light uses it. */
	online: boolean;
	/** Why it is offline, and since when. It can be old: LedFx only tries while a light uses it. */
	trouble?: Trouble;
	/** Where it is, for people to read. */
	address: string | null;
	/** How many LEDs it has. 0 until LedFx knows. */
	pixels: number;
	/** The grid its LEDs form, as the device says. Null when it says none. */
	rows: number | null;
	columns: number | null;
	/** Without its secrets. */
	config: Settings;
	/** The secrets that it has. */
	secrets: string[];
}

const at = (id: DeviceId) => ({ params: { path: { device_id: id } } });

function read(device: Shown | NotLoaded): Device {
	const shown = loaded<Shown>(device);
	return {
		id: device.id as DeviceId,
		name: device.name,
		type: device.type,
		isLoaded: shown !== undefined,
		online: shown?.online ?? false,
		trouble: shown?.trouble ?? undefined,
		address: shown?.address ?? null,
		pixels: shown?.pixel_count ?? 0,
		rows: shown?.rows ?? null,
		columns: shown?.columns ?? null,
		config: { ...shown?.config },
		secrets: shown?.secrets_set ?? []
	};
}

export async function getDevices(): Promise<Device[]> {
	// One type for each kind of device: this app reads what they have in common.
	return ((await answer(v2.GET('/api/v2/devices'))) as (Shown | NotLoaded)[]).map(read);
}

/** Adds a device. LedFx makes a light for it: its id is in the answer. */
export async function addDevice(
	type: string,
	config: Settings
): Promise<{ id: DeviceId; light: VirtualId | null }> {
	const device = (await answer(v2.POST('/api/v2/devices', { body: { type, config } }))) as Shown;
	return { id: device.id as DeviceId, light: device.own_virtual_id as VirtualId | null };
}

/** Changes some settings. LedFx keeps the others. */
export async function updateDevice(id: DeviceId, config: Settings): Promise<void> {
	await answer(v2.PATCH('/api/v2/devices/{device_id}', { ...at(id), body: { config } }));
}

export async function removeDevice(id: DeviceId): Promise<void> {
	await answer(v2.DELETE('/api/v2/devices/{device_id}', at(id)));
}

/** Lights LEDs of a device in place of what runs on it, for so many seconds. The rest is dark. */
export async function showPattern(
	id: DeviceId,
	parts: PatternPart[],
	seconds: number
): Promise<void> {
	const body = { parts, duration_s: seconds };
	await answer(v2.PUT('/api/v2/devices/{device_id}/test-pattern', { ...at(id), body }));
}

export async function endPattern(id: DeviceId): Promise<void> {
	await answer(
		v2.DELETE('/api/v2/devices/{device_id}/test-pattern', {
			...at(id),
			keepalive: true // also when the page is being closed
		})
	);
}

type SearchFor<Path> = Path extends `/api/v2/discovery/${infer Type}` ? Type : never;
/** The types that LedFx can search for. Its other searches find sound servers and brokers. */
export type DeviceSearch = Exclude<SearchFor<keyof paths>, 'sendspin' | 'mqtt'>;

/** Where an OpenRGB server listens. LedFx takes its own computer and OpenRGB's port for the rest. */
export type ServerAddress = components['schemas']['OpenRGBServer'];

export interface FoundDevice {
	/** Tells the results of one search apart. */
	key: string;
	type: string;
	name: string;
	/** Null for one that is plugged into LedFx's computer. */
	address: string | null;
	/** What to add it with. */
	config: Settings;
	/** The device that LedFx already has there. */
	id: DeviceId | null;
}

type Item = Extract<Found, { type: string }>;

/**
 * Searches for devices of one type, and adds none. Resolves when the search is over.
 * tell: gets all that were found so far, again and again.
 * server: for 'openrgb' only.
 */
export async function findDevices(
	type: DeviceSearch,
	tell: (found: FoundDevice[]) => void,
	signal: AbortSignal,
	server: ServerAddress = {}
): Promise<void> {
	await runJob(
		(signal) =>
			answer(
				type === 'openrgb'
					? v2.POST('/api/v2/discovery/openrgb', { body: server, signal })
					: v2.POST(`/api/v2/discovery/${type}`, { signal })
			),
		(each): each is Item => 'type' in each && each.type === type,
		(found) => tell(found.map(readFound)),
		signal
	);
}

function readFound(found: Item): FoundDevice {
	const { type, name, config, device_id } = found;
	return {
		key: JSON.stringify([type, config]),
		type,
		name,
		address: 'address' in found ? found.address : null,
		config: { ...config },
		id: device_id as DeviceId | null
	};
}
