import type { Grid } from '$lib/pads';
import { isGradient } from '$lib/schema/gradient';
import { renaming } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { VenueId, VirtualId } from '../types';

/** A group of lights that get a colour together: "pad set" in the API. A light is in one venue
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

/** Only what is given changes. Another size needs its pads with it. */
export async function updateVenue(
	id: VenueId,
	{ name, rows, columns, pads }: Partial<Grid & { name: string }>
): Promise<void> {
	await change(id, {
		name,
		...(pads && {
			grid: {
				rows,
				columns,
				pads: pads.map((pad) => (isGradient(pad) ? { gradient: pad } : { color: pad }))
			}
		})
	});
}

/** Exactly these. One that is in another venue leaves that one. */
export const setVenueLights = (id: VenueId, lights: VirtualId[]) =>
	change(id, { virtual_ids: lights, move: true });

export async function removeVenue(id: VenueId): Promise<void> {
	await answer(v2.DELETE('/api/v2/pad-sets/{pad_set_id}', at(id)));
}

/** Gives the venue's lights the colour of a pad, counted from 0. Their effects keep running. */
export async function pressPad(id: VenueId, pad: number): Promise<void> {
	await answer(
		v2.PUT('/api/v2/pad-sets/{pad_set_id}/active-pad', { ...at(id), body: { pad_index: pad } })
	);
}

/** Gives them their own colours back. */
export async function releasePads(id: VenueId): Promise<void> {
	await answer(v2.DELETE('/api/v2/pad-sets/{pad_set_id}/active-pad', at(id)));
}
