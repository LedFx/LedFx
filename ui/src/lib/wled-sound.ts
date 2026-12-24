// Sound for WLED: which devices can get it. LedFx's schema says their types.
import type { WledWithSound } from './api/v2/integrations';
import type { Device, Settings } from './api/types';
import type { LedFx } from './state/ledfx.svelte';

interface Wleds {
	types: string[];
	devices: Device[];
	/** As many can be chosen. */
	most: number;
}

/** The devices that an integration of this type can send to. */
export function wledsOf(ledfx: LedFx, integration: string): Wleds {
	const fields = ledfx
		.fieldsOf(ledfx.integrationType(integration))
		.flatMap((field) => (field.kind === 'references' && field.source === 'devices' ? [field] : []));
	const types = fields.flatMap((field) => field.types);
	return {
		types,
		devices: ledfx.devices.filter(({ type }) => types.includes(type)),
		most: Math.min(...fields.map(({ max }) => max ?? Infinity))
	};
}

/** The types of integrations that can send something to a device of this type. */
export const integrationsFor = (ledfx: LedFx, device: Device) =>
	ledfx.integrationTypes.filter(
		({ id, canAdd }) => canAdd && wledsOf(ledfx, id).types.includes(device.type)
	);

/** A new one sends to the WLEDs that LedFx has. Without any, or with too many, it sends to all in the network. */
export function startOf(ledfx: LedFx): Settings {
	const { devices, most } = wledsOf(ledfx, 'wled_audio_sync');
	if (devices.length === 0 || devices.length > most) return {};
	return { send_to: 'chosen', device_ids: devices.map(({ id }) => id) };
}

const TONES: Partial<Record<WledWithSound['state'], 'good' | 'neutral'>> = {
	ready: 'good',
	lit_by_ledfx: 'neutral',
	restarting: 'neutral',
	not_checked: 'neutral'
};

/** Of how the sound is with a WLED, for its dot. */
export const toneOf = ({ state }: WledWithSound) => TONES[state] ?? 'bad';
