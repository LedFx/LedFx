// Home Assistant, MQTT, QLC+ and lighting desks.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { IntegrationId, Settings } from '../types';
import { runJob, type Found } from './jobs';
import { loaded, type NotLoaded } from './not-loaded';
import { STARTS } from './schemas';

type Shown = components['schemas']['Integration_mqtt'];
/** Why it isn't connected, in a sentence for people, and since when. */
export type Trouble = components['schemas']['Trouble'];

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
		isDeskPaused: (shown as { dmx_paused?: boolean | null } | undefined)?.dmx_paused ?? undefined
	};
}

export async function getIntegrations(): Promise<Integration[]> {
	// One type for each kind of integration: this app reads what they have in common.
	return ((await answer(v2.GET('/api/v2/integrations'))) as (Shown | NotLoaded)[]).map(
		readIntegration
	);
}

/** An MQTT broker, or a Home Assistant, which doesn't say which broker it uses. */
export type FoundBroker = components['schemas'][
	| 'FoundBroker'
	| 'FoundHomeAssistant'];

/** Searches the network, and adds nothing. tell: gets all that were found so far. */
export async function findBrokers(
	tell: (found: FoundBroker[]) => void,
	signal: AbortSignal
): Promise<void> {
	await runJob(
		(signal) => answer(v2.POST('/api/v2/discovery/mqtt', { signal })),
		(each: Found): each is FoundBroker => 'found' in each,
		tell,
		signal
	);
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

export async function removeIntegration(id: IntegrationId): Promise<void> {
	await answer(v2.DELETE('/api/v2/integrations/{integration_id}', at(id)));
}
