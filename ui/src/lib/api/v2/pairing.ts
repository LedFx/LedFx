// A bridge or a light that lets LedFx in only after somebody pressed its button.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { DeviceId, HubId, VirtualId } from '../types';
import { getOwnLight } from './devices';
import type { Offer } from './found';
import { followJob } from './jobs';

type Schemas = components['schemas'];
export type NewPairing = Schemas['HuePairing'] | Schemas['NanoleafPairing'];
/** What LedFx was let in by: a hub, or a device with its own light. */
export type Paired = { hub: HubId } | { device: DeviceId; light: VirtualId | null };

/** What to pair with for something that LedFx found. */
export function pairingOf({ type, address, config: { port, name } }: Offer): NewPairing {
	// Only a light has more than its address. A bridge says the rest itself.
	const more = type === 'nanoleaf' ? { port, name } : {};
	return { type, address, ...more } as NewPairing;
}

/**
 * Pairs with something new, or again with a hub that LedFx has. Somebody has to press its button
 * meanwhile: tell gets LedFx's words for that, once it has any. It is called from when LedFx has
 * begun. Gives nothing when the signal aborts, which cancels the pairing: a later press would let
 * LedFx in.
 */
export async function pair(
	target: NewPairing | HubId,
	tell: (whatToDo?: string) => void,
	signal: AbortSignal
): Promise<Paired | undefined> {
	let id: string | undefined;
	const start = async () => {
		const job = await answer(
			typeof target === 'string'
				? v2.POST('/api/v2/hubs/{hub_id}/pairing', { params: { path: { hub_id: target } } })
				: v2.POST('/api/v2/pairing', { body: target })
		);
		id = job.id;
		return job;
	};
	const ended = await followJob(
		start,
		({ progress }) => tell((progress as Schemas['WaitingFor'] | null)?.what_to_do),
		signal
	);
	if (!ended && id) {
		const params = { path: { job_id: id } };
		// It may have ended by itself.
		await answer(v2.POST('/api/v2/jobs/{job_id}/cancel', { params })).catch(() => {});
	}
	const result = ended?.result as Schemas['Paired'] | undefined;
	if (result?.hub_id) return { hub: result.hub_id as HubId };
	if (!result?.device_id) return undefined;
	const device = result.device_id as DeviceId;
	return { device, light: await getOwnLight(device) };
}
