// Effects that somebody is making. LedFx draws one on a light in place of the light's own, stores
// nothing of it, and ends it when nobody has renewed it for a while.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { VirtualId } from '../types';

type Schemas = components['schemas'];
export type LightLost = Schemas['LightLost'];
/** What a draft hears: what every effect does, or a made-up beat of its own. */
export type DraftSound = Schemas['DraftSound'];

/** An effect that a light runs, or ran before. */
export interface EffectOnLight {
	light: VirtualId;
	type: string;
}

/** What it is drawn on. */
export interface Shape {
	pixels: number;
	/** 1 for a strip. */
	rows: number;
}

export interface EffectDraft {
	id: string;
	/** The light that shows it. */
	light: VirtualId | null;
	/** Why it no longer does, unless it was taken off here. */
	lost: LightLost | null;
	/** Goes up with each change that LedFx takes. */
	revision: number;
	/** The last change can't be drawn, so the one before it shows. */
	isStale: boolean;
	slowed: Schemas['EffectDraft']['slowed'];
	/** The node that takes the most time, while it is slowed. */
	slowestNode: string | null;
	problem: Schemas['DraftProblem'] | null;
	sound: DraftSound;
	/** Its light's, which it keeps when it leaves that. null: it was on none, and has no picture. */
	shape: Shape | null;
}

/** Longer than the minute after which a browser wakes a page that nobody looks at. */
const DURATION_S = 150;
/** Until the page renews it. One that goes before it has the draft's id can't end it. */
const START_S = 5;

const at = (id: string) => ({ params: { path: { draft_id: id } } });

const draftOf = (draft: Schemas['EffectDraft']): EffectDraft => ({
	id: draft.id,
	light: draft.virtual_id as VirtualId | null,
	lost: draft.light_lost,
	revision: draft.revision,
	isStale: draft.running_revision < draft.revision,
	slowed: draft.slowed,
	slowestNode: draft.slowest_node,
	problem: draft.problem,
	sound: draft.sound,
	shape: draft.shape && { pixels: draft.shape.pixel_count, rows: draft.shape.rows }
});

/**
 * What to change, and where to show it. effect: the saved one that it is to change, if any. shape: for
 * one that starts on no light. asOnLight: on that light, it has the brightness and the other settings of
 * every effect that this one has or had there, also once it is saved. It has to be renewed at once.
 */
export async function startDraft(
	definition: object,
	{
		effect,
		light,
		sound,
		shape,
		asOnLight
	}: {
		effect: string | null;
		light: VirtualId | null;
		sound: DraftSound;
		shape?: Shape;
		asOnLight?: EffectOnLight;
	}
): Promise<EffectDraft> {
	const body = {
		definition: definition as never,
		effect_id: effect,
		virtual_id: light,
		duration_s: START_S,
		sound,
		shape: shape && { pixel_count: shape.pixels, rows: shape.rows },
		as_on_light: asOnLight && { virtual_id: asOnLight.light, type: asOnLight.type }
	};
	return draftOf(await answer(v2.POST('/api/v2/effect-drafts', { body })));
}

export const getDraft = async (id: string): Promise<EffectDraft> =>
	draftOf(await answer(v2.GET('/api/v2/effect-drafts/{draft_id}', at(id))));

const update = async (id: string, body: Schemas['EffectDraftUpdatePartial']) =>
	draftOf(await answer(v2.PATCH('/api/v2/effect-drafts/{draft_id}', { ...at(id), body })));

/** Without any changes it only goes on for longer. */
export const changeDraft = (
	id: string,
	{ definition, sound }: { definition?: object; sound?: DraftSound } = {}
): Promise<EffectDraft> =>
	update(id, { definition: definition as never, sound, duration_s: DURATION_S });

/** null: on none, and its light goes on with its own effect. */
export const moveDraft = (id: string, light: VirtualId | null): Promise<EffectDraft> =>
	update(id, { virtual_id: light });

/** In place of a saved effect, or as a new one. The draft ends, and its light runs what was saved. */
export async function saveDraft(
	id: string,
	as: { effect: string } | { name: string }
): Promise<string> {
	const body = 'effect' in as ? { effect_id: as.effect } : { name: as.name };
	const saved = v2.POST('/api/v2/effect-drafts/{draft_id}/save', { ...at(id), body });
	return (await answer(saved)).id;
}

/** Also while the page goes. */
export async function endDraft(id: string): Promise<void> {
	await answer(v2.DELETE('/api/v2/effect-drafts/{draft_id}', { ...at(id), keepalive: true }));
}
