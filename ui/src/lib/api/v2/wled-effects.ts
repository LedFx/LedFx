// The effects that a WLED draws itself. LedFx asks the WLED each time, and nothing tells of a change.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, IntegrationId } from '../types';

type Shown = components['schemas']['WledEffects'];
/** What it is called, and what of the sound it follows. The number is WLED's own. */
export interface WledEffect extends Pick<
	components['schemas']['WledEffect'],
	'id' | 'name' | 'follows'
> {
	/** On a plain strip it is mostly one colour. */
	needsMatrix: boolean;
}

/** Some of a WLED's LEDs, with an effect of their own. */
export interface WledSegment {
	/** Its number, by which WLED calls one that has no name. */
	id: number;
	name?: string;
	isOn: boolean;
	isMatrix: boolean;
	effect: WledEffect['id'];
}

export interface WledEffects {
	isOn: boolean;
	/** It changes its effect by itself, until somebody chooses one. */
	runsPlaylist: boolean;
	effects: WledEffect[];
	segments: WledSegment[];
}

const read = ({ is_on, runs_playlist, effects, segments }: Shown): WledEffects => ({
	isOn: is_on,
	runsPlaylist: runs_playlist,
	effects: effects.map(({ needs_matrix, ...effect }) => ({ ...effect, needsMatrix: needs_matrix })),
	segments: segments.map(({ id, name, is_on, is_matrix, wled_effect_id }) => ({
		id,
		name: name ?? undefined,
		isOn: is_on,
		isMatrix: is_matrix,
		effect: wled_effect_id
	}))
});

const PATH = '/api/v2/integrations/{integration_id}/devices/{device_id}/wled-effect';

export async function getWledEffects(
	integration_id: IntegrationId,
	device_id: DeviceId
): Promise<WledEffects> {
	return read(await answer(v2.GET(PATH, { params: { path: { integration_id, device_id } } })));
}

/** Gives what the WLED shows then. */
export async function chooseWledEffect(
	integration_id: IntegrationId,
	device_id: DeviceId,
	segment_id: WledSegment['id'],
	wled_effect_id: WledEffect['id']
): Promise<WledEffects> {
	const params = { path: { integration_id, device_id } };
	return read(await answer(v2.PATCH(PATH, { params, body: { segment_id, wled_effect_id } })));
}
