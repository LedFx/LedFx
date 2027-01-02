// What the buttons and faders of a program or a desk do in LedFx, by the OSC message that each sends.
// It is the same for all integrations that hear them.
import { isForFader, type OscDoes, type OscRange } from '$lib/osc';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { PlaylistId, SceneId, VenueId, VirtualId } from '../types';

type Schemas = components['schemas'];
type StoredMapping = Schemas['ControlMapping'];
export type StoredOscMapping = StoredMapping & { control: { type: 'osc' } };
type Action = StoredOscMapping['action'];
type Body = Schemas['ControlMappingBody'];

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
	/** The slider of every effect or of one type, and the part of it, as shares. */
	slider?: { setting: string; effect: string | null; from: number; to: number };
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
	/** Why it failed or did nothing, in a sentence for people. */
	why?: string;
	/** The link that this is about, if it has one: of several, the first with this outcome. */
	link?: string;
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

const LIST = '/api/v2/control-mappings';
const ONE = '/api/v2/control-mappings/{control_mapping_id}';
const at = (control_mapping_id: string) => ({ params: { path: { control_mapping_id } } });

/** What a new one starts with. */
export const NEW_OSC_DRAFT: OscDraft = {
	message: '',
	active: true,
	light: null,
	whenPressed: 'switch',
	atBottom: 0,
	atTop: 1
};

export function linkOf(mapping: StoredOscMapping): OscLink {
	const { id, control, active = true, action } = mapping;
	const { message, sends_at_bottom = 0, sends_at_top = 1 } = control;
	const range = { atBottom: sends_at_bottom, atTop: sends_at_top };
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
		case 'effect_slider': {
			const {
				setting,
				effect_type: effect = null,
				from_share: from = 0,
				to_share: to = 1
			} = action;
			const light = (action.virtual_id ?? null) as VirtualId | null;
			return { does: 'slider', light, slider: { setting, effect, from, to } };
		}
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
		case 'slider': {
			const { setting, effect, from, to } = draft.slider!;
			const moves = { setting, effect_type: effect, from_share: from, to_share: to };
			return { type: 'effect_slider', virtual_id: draft.light, ...moves };
		}
	}
}

export function bodyOf(draft: OscDraft): Body {
	const { message, active, atBottom, atTop } = draft;
	const range = isForFader(draft.does) ? { sends_at_bottom: atBottom, sends_at_top: atTop } : {};
	return { control: { type: 'osc', message, ...range }, active, action: actionOf(draft) };
}

export function liveOf(live: Schemas['LiveOsc']): OscLive {
	return {
		ports: { UDP: live.udp.why_not?.reason, TCP: live.tcp.why_not?.reason },
		messages: live.messages.map(
			({ message, value, times, last_heard_at, outcome, why, mappings }) => ({
				message,
				value,
				times,
				at: Date.parse(last_heard_at),
				outcome,
				why: why?.reason,
				link: mappings.find((mapping) => mapping.outcome === outcome)?.control_mapping_id
			})
		),
		unreadable: live.unreadable,
		leftOut: live.left_out,
		isTcpWithoutFrames: live.tcp_without_frames
	};
}

export async function getOscLinks(): Promise<OscLink[]> {
	const isOsc = (each: StoredMapping): each is StoredOscMapping => each.control.type === 'osc';
	return (await answer(v2.GET(LIST))).filter(isOsc).map(linkOf);
}

/** Adds a link, or with its id changes it. */
export async function saveOscLink(link: OscDraft & { id?: string }): Promise<void> {
	const body = bodyOf(link);
	await (link.id === undefined
		? answer(v2.POST(LIST, { body }))
		: answer(v2.PATCH(ONE, { ...at(link.id), body })));
}

export async function setOscLinkActive(link: string, active: boolean): Promise<void> {
	await answer(v2.PATCH(ONE, { ...at(link), body: { active } }));
}

export async function removeOscLink(link: string): Promise<void> {
	await answer(v2.DELETE(ONE, at(link)));
}
