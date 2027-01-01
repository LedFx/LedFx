// What the buttons and faders of a program or a desk do in LedFx, by the OSC message that each sends.
import type { OscDoes, OscRange } from '$lib/osc';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { IntegrationId, PlaylistId, SceneId, VenueId, VirtualId } from '../types';

type Schemas = components['schemas'];
export type StoredOscMapping = Schemas['OscMapping'];
type Action = StoredOscMapping['action'];
type Body = Schemas['OscMappingBody'];

export interface OscDraft extends OscRange {
	/** Its address, and the texts that come with it. */
	message: string;
	active: boolean;
	/** Not chosen yet, as what it is for. */
	does?: OscDoes;
	scene?: SceneId;
	playlist?: PlaylistId;
	venue?: VenueId;
	/** Counted from 0. */
	pad?: number;
	/** Null for all lights. */
	light: VirtualId | null;
	/** Lights off, or a pad: each press switches it, or it is on while the button is. */
	whenPressed: 'switch' | 'follow';
}
export type OscLink = OscDraft & { id: string };

export interface OscHeard {
	message: string;
	/** The last number in it. */
	value: number | null;
	/** How often it came. */
	times: number;
	/** When it came last, in milliseconds. */
	at: number;
	outcome: Schemas['Outcome'];
	/** Why it failed, in a sentence for people. */
	why?: string;
}
export interface OscLive {
	/** Why LedFx can't listen there. */
	ports: Record<'UDP' | 'TCP', string | undefined>;
	/** Each once, newest first. */
	messages: OscHeard[];
	/** How many things came that were no OSC. */
	unreadable: number;
	/** How many packets were too many. */
	leftOut: number;
	/** A program sends over TCP without saying where a message ends. */
	isTcpWithoutFrames: boolean;
}

const LIST = '/api/v2/integrations/{integration_id}/osc-mappings';
const ONE = '/api/v2/integrations/{integration_id}/osc-mappings/{osc_mapping_id}';
const at = (integration_id: IntegrationId) => ({ params: { path: { integration_id } } });
const atOne = (integration_id: IntegrationId, osc_mapping_id: string) => ({
	params: { path: { integration_id, osc_mapping_id } }
});

/** What a new one starts with. */
export const NEW_OSC_DRAFT: OscDraft = {
	message: '',
	active: true,
	light: null,
	whenPressed: 'switch',
	darkAt: 0,
	fullAt: 1
};

export function linkOf(mapping: StoredOscMapping): OscLink {
	const { id, message, active = true, dark_at = 0, full_at = 1, action } = mapping;
	const range = { darkAt: dark_at, fullAt: full_at };
	return { ...NEW_OSC_DRAFT, id, message, active, ...range, ...choiceOf(action) };
}

function choiceOf(action: Action): Partial<OscDraft> {
	switch (action.type) {
		case 'start_scene':
			return { does: 'scene', scene: action.scene_id as SceneId };
		case 'start_playlist':
			return { does: 'playlist', playlist: action.playlist_id as PlaylistId };
		case 'next_scene':
			return { does: 'next' };
		case 'stop_playlist':
			return { does: 'stop' };
		case 'lights_off':
			return { does: 'off', whenPressed: action.when_pressed };
		case 'press_pad':
			return {
				does: 'pad',
				venue: action.pad_set_id as VenueId,
				pad: action.pad_index,
				whenPressed: action.when_pressed
			};
		case 'brightness':
			return { does: 'brightness', light: (action.virtual_id ?? null) as VirtualId | null };
	}
}

/** For one that is complete. */
function actionOf(draft: OscDraft): Action {
	switch (draft.does!) {
		case 'scene':
			return { type: 'start_scene', scene_id: draft.scene! };
		case 'playlist':
			return { type: 'start_playlist', playlist_id: draft.playlist! };
		case 'next':
			return { type: 'next_scene' };
		case 'stop':
			return { type: 'stop_playlist' };
		case 'off':
			return { type: 'lights_off', when_pressed: draft.whenPressed };
		case 'pad':
			return {
				type: 'press_pad',
				pad_set_id: draft.venue!,
				pad_index: draft.pad!,
				when_pressed: draft.whenPressed
			};
		case 'brightness':
			return { type: 'brightness', virtual_id: draft.light };
	}
}

export function bodyOf(draft: OscDraft): Body {
	const { message, active, darkAt, fullAt } = draft;
	const range = draft.does === 'brightness' ? { dark_at: darkAt, full_at: fullAt } : {};
	return { message, active, action: actionOf(draft), ...range };
}

export function liveOf(live: Schemas['LiveOsc']): OscLive {
	return {
		ports: { UDP: live.udp.why_not?.reason, TCP: live.tcp.why_not?.reason },
		messages: live.messages.map(({ message, value, times, last_heard_at, outcome, why }) => ({
			message,
			value,
			times,
			at: Date.parse(last_heard_at),
			outcome,
			why: why?.reason
		})),
		unreadable: live.unreadable,
		leftOut: live.left_out,
		isTcpWithoutFrames: live.tcp_without_frames
	};
}

export async function getOscLinks(id: IntegrationId): Promise<OscLink[]> {
	return (await answer(v2.GET(LIST, at(id)))).map(linkOf);
}

/** Adds a link, or with its id changes it. */
export async function saveOscLink(
	id: IntegrationId,
	link: OscDraft & { id?: string }
): Promise<void> {
	const body = bodyOf(link);
	await (link.id === undefined
		? answer(v2.POST(LIST, { ...at(id), body }))
		: answer(v2.PATCH(ONE, { ...atOne(id, link.id), body })));
}

export async function setOscLinkActive(
	id: IntegrationId,
	link: string,
	active: boolean
): Promise<void> {
	await answer(v2.PATCH(ONE, { ...atOne(id, link), body: { active } }));
}

export async function removeOscLink(id: IntegrationId, link: string): Promise<void> {
	await answer(v2.DELETE(ONE, atOne(id, link)));
}
