import { isGradient } from '$lib/schema/gradient';
import { renaming } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { VenueId, VirtualId } from '../types';

export interface Grid {
	rows: number;
	columns: number;
	/** A CSS color or gradient for each place, row by row. */
	pads: string[];
}

/** A group of lights that get a color together: "pad set" in the API. A light is in one venue
 * at most. */
export interface Venue extends Grid {
	id: VenueId;
	name: string;
	lights: VirtualId[];
	/** The pad that is on, counted from 0. */
	pressed: number | null;
	/** Those that don't show it. */
	notShownOn: { light: VirtualId; reason: components['schemas']['PadNotShown'] }[];
	/** A lighting desk has a say in it, and doesn't while it is paused. */
	desk: { isPaused: boolean } | undefined;
}

const at = (id: VenueId) => ({ params: { path: { pad_set_id: id } } });

export async function getVenues(): Promise<Venue[]> {
	const venues = await answer(v2.GET('/api/v2/pad-sets'));
	return venues.map(
		({
			id,
			name,
			virtual_ids,
			grid: { rows, columns, pads },
			active_pad_index,
			pad_not_shown_on,
			dmx_mapped,
			dmx_paused
		}) => ({
			id: id as VenueId,
			name,
			lights: virtual_ids as VirtualId[],
			rows,
			columns,
			pads: pads.map(({ color, gradient }) => (color ?? gradient)!), // always one of them
			pressed: active_pad_index,
			notShownOn: pad_not_shown_on.map(({ virtual_id, reason }) => ({
				light: virtual_id as VirtualId,
				reason
			})),
			desk: dmx_mapped ? { isPaused: dmx_paused } : undefined
		})
	);
}

async function change(
	id: VenueId,
	body: components['schemas']['PadSetUpdatePartial']
): Promise<void> {
	const names = { 'grid.rows': 'rows', 'grid.columns': 'columns' };
	await renaming(names, answer(v2.PATCH('/api/v2/pad-sets/{pad_set_id}', { ...at(id), body })));
}

export const setVenueDeskPaused = (id: VenueId, dmx_paused: boolean) => change(id, { dmx_paused });

/** With a rainbow on its pads. A light that is in another venue leaves that one. */
export async function addVenue(name: string, lights: VirtualId[]): Promise<VenueId> {
	const body = { name, virtual_ids: lights, move: true };
	const venue = await answer(v2.POST('/api/v2/pad-sets', { body }));
	return venue.id as VenueId;
}

/** Only what is given changes. In another size each pad keeps its row and column. */
export async function updateVenue(
	id: VenueId,
	{ name, ...grid }: { name?: string; rows?: number; columns?: number }
): Promise<void> {
	await change(id, { name, ...(Object.keys(grid).length > 0 && { grid }) });
}

/** Colors or gradients by pad, counted from 0. The others stay, as somebody else may change them now. */
export async function changePads(id: VenueId, changed: Record<string, string>): Promise<void> {
	const pads = Object.entries(changed);
	const names = Object.fromEntries(pads.map(([pad], at) => [`changed_pads.${at}`, pad]));
	const changed_pads = pads.map(([pad, value]) => ({
		pad_index: Number(pad),
		...(isGradient(value) ? { gradient: value } : { color: value })
	}));
	await renaming(names, change(id, { changed_pads }));
}

/** Exactly these. One that is in another venue leaves that one. */
export const setVenueLights = (id: VenueId, lights: VirtualId[]) =>
	change(id, { virtual_ids: lights, move: true });

export async function removeVenue(id: VenueId): Promise<void> {
	await answer(v2.DELETE('/api/v2/pad-sets/{pad_set_id}', at(id)));
}

/** Gives the venue's lights the color of a pad, counted from 0. Their effects keep running. */
export async function pressPad(id: VenueId, pad: number): Promise<void> {
	await answer(
		v2.PUT('/api/v2/pad-sets/{pad_set_id}/active-pad', { ...at(id), body: { pad_index: pad } })
	);
}

/** Gives them their own colors back. */
export async function releasePads(id: VenueId): Promise<void> {
	await answer(v2.DELETE('/api/v2/pad-sets/{pad_set_id}/active-pad', at(id)));
}
