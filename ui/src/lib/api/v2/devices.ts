import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, HubId, PatternPart, Settings, VirtualId } from '../types';
import type { Trouble } from './integrations';
import { followJob } from './jobs';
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
	/** Nothing answered when LedFx last asked it something, which can be long ago. Not a fault yet. */
	isSilent: boolean;
	/** Why it is offline, and since when. It can be old: LedFx only tries while a light uses it. */
	trouble?: Trouble;
	/** The bridge or server that it is behind. */
	hub: HubId | null;
	/** Where it is, for people to read. */
	address: string | null;
	/** How many LEDs it has. 0 until LedFx knows. */
	pixels: number;
	/** The grid its LEDs form, as the device says. Null when it says none. */
	rows: number | null;
	columns: number | null;
	/** How many frames a second it gets at most: fewer than are set if the light can't show those. */
	frameRate?: number;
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
		isSilent: !!shown?.online && shown.contact === 'no_answer',
		trouble: shown?.trouble ?? undefined,
		hub: ('hub_id' in device ? device.hub_id : null) as HubId | null,
		address: shown?.address ?? null,
		pixels: shown?.pixel_count ?? 0,
		rows: shown?.rows ?? null,
		columns: shown?.columns ?? null,
		frameRate: shown?.frame_rate,
		config: { ...shown?.config },
		secrets: shown?.secrets_set ?? []
	};
}

export async function getDevices(): Promise<Device[]> {
	// One type for each kind of device: this app reads what they have in common.
	return ((await answer(v2.GET('/api/v2/devices'))) as (Shown | NotLoaded)[]).map(read);
}

export async function getDevice(id: DeviceId): Promise<Device> {
	return read((await answer(v2.GET('/api/v2/devices/{device_id}', at(id)))) as Shown | NotLoaded);
}

/** Adds a device. LedFx makes a light for it: its id is in the answer. */
export async function addDevice(
	type: string,
	config: Settings,
	/** For one that is behind a bridge or a server. */
	hub?: HubId
): Promise<{ id: DeviceId; light: VirtualId | null }> {
	const body = { type, config, ...(hub && { hub_id: hub }) };
	const device = (await answer(v2.POST('/api/v2/devices', { body }))) as Shown;
	return { id: device.id as DeviceId, light: device.own_virtual_id as VirtualId | null };
}

/** The light that a device makes by itself. */
export async function getOwnLight(id: DeviceId): Promise<VirtualId | null> {
	const device = (await answer(v2.GET('/api/v2/devices/{device_id}', at(id)))) as Shown;
	return device.own_virtual_id as VirtualId | null;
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

/**
 * Searches for devices of one type. LedFx puts what it finds on its own list, and adds none. Resolves
 * when the search is over.
 */
export async function searchDevices(type: string, signal: AbortSignal): Promise<void> {
	// LedFx's schemas say which types can be searched for: the generated paths are those of this version.
	const path = `/api/v2/discovery/${type}` as '/api/v2/discovery/wled';
	await followJob(
		(signal) => answer(v2.POST(path, { signal })),
		() => {},
		signal
	);
}
