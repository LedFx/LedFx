// Home Assistant, MQTT, QLC+ and lighting desks.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, IntegrationId, Settings } from '../types';
import { followJob, readJob, runJob, type Found } from './jobs';
import { loaded, type NotLoaded } from './not-loaded';
import { STARTS } from './schemas';

type Shown = components['schemas']['Integration_mqtt'];
/** Why it isn't connected, in a sentence for people, and since when. */
export type Trouble = components['schemas']['Trouble'];

type ShownWled = components['schemas']['ChosenWled'];
/** A WLED that gets the sound. */
export interface WledWithSound {
	id: DeviceId;
	state: ShownWled['state'];
	/** How it is with it, in a sentence for people. */
	reason: string;
	/** What setting it up would change in it. */
	changes: ShownWled['changes'];
	/** LedFx lights it, whatever its state, so its own effects don't show. */
	isLit: boolean;
	/** The last time it was set up: a job that still runs, or how it ended. */
	setUpJob?: string;
}

export interface Integration {
	id: IntegrationId;
	name: string;
	type: string;
	/** LedFx knows its type and can use its settings. If not, it can only be removed. */
	isLoaded: boolean;
	active: boolean;
	/** LedFx keeps trying while it connects, also after a refusal. */
	state: Shown['status'];
	trouble?: Trouble;
	/** Without its secrets. */
	config: Settings;
	/** The secrets that it has. */
	secrets: string[];
	/** Only for a lighting desk: it goes on listening, and lets go of the lights. */
	isDeskPaused?: boolean;
	/** Only for one that sends sound to WLEDs that somebody chose. */
	wleds?: WledWithSound[];
}

const at = (id: IntegrationId) => ({ params: { path: { integration_id: id } } });

export function readIntegration(integration: Shown | NotLoaded): Integration {
	const shown = loaded<Shown>(integration);
	return {
		id: integration.id as IntegrationId,
		name: integration.name,
		type: integration.type,
		isLoaded: shown !== undefined,
		active: shown?.active ?? false,
		state: shown?.status ?? 'off',
		trouble: shown?.trouble ?? undefined,
		config: { ...shown?.config },
		secrets: shown?.secrets_set ?? [],
		isDeskPaused: shown?.dmx_paused ?? undefined,
		wleds: shown?.devices?.map(
			({ device_id, state, reason, changes, lit_by_ledfx, set_up_job_id }) => ({
				id: device_id as DeviceId,
				state,
				reason,
				changes,
				isLit: lit_by_ledfx,
				setUpJob: set_up_job_id ?? undefined
			})
		)
	};
}

export async function getIntegrations(): Promise<Integration[]> {
	// One type for each kind of integration: this app reads what they have in common.
	return ((await answer(v2.GET('/api/v2/integrations'))) as (Shown | NotLoaded)[]).map(
		readIntegration
	);
}

/** An MQTT broker, or a Home Assistant, which doesn't say which broker it uses. */
export type FoundBroker = components['schemas']['FoundBroker' | 'FoundHomeAssistant'];

/** Searches the network, and adds nothing. tell: gets all that were found so far. */
export async function findBrokers(
	tell: (found: FoundBroker[]) => void,
	signal: AbortSignal
): Promise<void> {
	await runJob(
		(signal) => answer(v2.POST('/api/v2/discovery/mqtt', { signal })),
		(each: Found): each is FoundBroker =>
			'found' in each && (each.found === 'broker' || each.found === 'home_assistant'),
		tell,
		signal
	);
}

export type FoundMusicAssistant = components['schemas']['FoundMusicAssistant'];

export async function findMusicAssistants(
	tell: (found: FoundMusicAssistant[]) => void,
	signal: AbortSignal
): Promise<void> {
	await runJob(
		(signal) => answer(v2.POST('/api/v2/discovery/music-assistant', { signal })),
		(each: Found): each is FoundMusicAssistant =>
			'found' in each && each.found === 'music_assistant',
		tell,
		signal
	);
}

/** One of Music Assistant's, or a group of them. */
export interface Speaker {
	id: string;
	name: string;
	isThere: boolean;
	isPlaying: boolean;
}

/** Those of a Music Assistant that LedFx is connected to. */
export async function getSpeakers(id: IntegrationId): Promise<Speaker[]> {
	const speakers = await answer(v2.GET('/api/v2/integrations/{integration_id}/speakers', at(id)));
	return speakers.map(({ id, name, online, is_playing }) => ({
		id,
		name,
		isThere: online,
		isPlaying: is_playing
	}));
}

/** Adds one and turns it on. */
export async function addIntegration(type: string, config: Settings): Promise<IntegrationId> {
	const body = { type, config: { ...STARTS[type], ...config }, active: true };
	return ((await answer(v2.POST('/api/v2/integrations', { body }))) as Shown).id as IntegrationId;
}

const change = async (
	id: IntegrationId,
	body: { config?: Settings; active?: boolean; dmx_paused?: boolean }
) => {
	await answer(v2.PATCH('/api/v2/integrations/{integration_id}', { ...at(id), body }));
};
/** Changes some settings. LedFx keeps the others, and connects again. */
export const updateIntegration = (id: IntegrationId, config: Settings) => change(id, { config });
export const setIntegrationActive = (id: IntegrationId, active: boolean) => change(id, { active });
export const setDeskPaused = (id: IntegrationId, dmx_paused: boolean) => change(id, { dmx_paused });

/**
 * Changes what a WLED needs to follow the sound, and restarts it. That goes on after this resolves,
 * for minutes with some: `setUpJob` says which job does it.
 */
export async function setUpWled(integration_id: IntegrationId, device_id: DeviceId): Promise<void> {
	const url = '/api/v2/integrations/{integration_id}/devices/{device_id}/set-up';
	await answer(v2.POST(url, { params: { path: { integration_id, device_id } } }));
}

/**
 * Follows that job to its end. Gives the other settings of the WLED that aren't as they were.
 * Leaving it doesn't end it.
 */
export async function endOfSetUp(job_id: string, signal: AbortSignal): Promise<string[]> {
	const job = await followJob(
		(signal) => readJob(job_id, signal),
		() => {},
		signal
	);
	const result = job?.result;
	return result && 'also_changed' in result ? result.also_changed : [];
}

export async function removeIntegration(id: IntegrationId): Promise<void> {
	await answer(v2.DELETE('/api/v2/integrations/{integration_id}', at(id)));
}
