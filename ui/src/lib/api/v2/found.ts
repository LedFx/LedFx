// What LedFx finds by itself, and doesn't have yet.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, Settings } from '../types';

type Entry = components['schemas']['FoundDevice'];
type Answer = components['schemas']['FoundDevices'];

export interface Offer {
	/** The same at another address too. */
	key: string;
	type: string;
	/** Text from a stranger: anything on the network can say anything. */
	name: string;
	/** Null for one that is plugged into LedFx's computer, or isn't heard now. */
	address: string | null;
	/** What somebody has to do to use it. */
	nextStep: Entry['next_step'];
	/** What to add it with. Of a bridge or a server: where it is. */
	config: Settings;
	/** LedFx's device that was at another address. */
	id: DeviceId | null;
	/** How many devices are behind it. Null for a device, and when it doesn't say. */
	count: number | null;
	isIgnored: boolean;
}

export interface OnNetwork {
	state: Answer['state'];
	/** What keeps LedFx from finding anything, or some kinds of devices. In its words. */
	reason: string | null;
	/** One of its own searches runs. */
	isSearching: boolean;
	/** By name. */
	offers: Offer[];
}

export async function getOnNetwork(): Promise<OnNetwork> {
	const { state, reason, searching, items } = await answer(v2.GET('/api/v2/found-devices'));
	return {
		state,
		reason,
		isSearching: searching,
		offers: items.map((each) => ({
			key: each.key,
			type: each.type,
			name: each.name,
			address: each.address,
			nextStep: each.next_step,
			config: { ...each.add },
			id: each.device_id as DeviceId | null,
			count: each.device_count,
			isIgnored: each.ignored
		}))
	};
}

/** Offers it no more, also after a restart, or again. */
export async function ignoreOffer(key: string, ignored: boolean): Promise<void> {
	await answer(
		v2.PATCH('/api/v2/found-devices/{key}', { params: { path: { key } }, body: { ignored } })
	);
}
