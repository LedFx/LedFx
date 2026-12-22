// What the search of a type of device needs. Which types can be searched for is in their schema.
import type { DeviceSearch, DeviceType } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';

interface DeviceSearchKind {
	/** It asks a server whose address can be typed, so it has a search of its own. */
	server?: true;
	/** A setting to offer beside a result. */
	option?: { key: string; label: () => string };
}

const DEVICE_SEARCHES: Record<DeviceSearch, DeviceSearchKind> = {
	wled: {},
	lifx: {},
	launchpad: {
		option: { key: 'create_segments', label: m.device_searches_pad_groups }
	},
	openrgb: { server: true }
};
const isKnown = (type: string): type is DeviceSearch => type in DEVICE_SEARCHES;

/** The types that this LedFx can search for, and this app knows how. */
export const searchable = (types: DeviceType[]) =>
	types.flatMap(({ id, name, discoverable }) =>
		discoverable && isKnown(id) ? [{ id, name, ...DEVICE_SEARCHES[id] }] : []
	);
export type Searchable = ReturnType<typeof searchable>[number];
