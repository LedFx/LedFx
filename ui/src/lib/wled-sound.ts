// Sound for WLED: which devices can get it. LedFx's schema says their types.
import type { Device, Settings } from './api/types';
import type { LedFx } from './state/ledfx.svelte';

/** The devices that an integration of this type can send to. */
export function wledsOf(ledfx: LedFx, integration: string): { types: string[]; devices: Device[] } {
	const types = ledfx
		.fieldsOf(ledfx.integrationType(integration))
		.flatMap((field) =>
			field.kind === 'references' && field.source === 'devices' ? field.types : []
		);
	return { types, devices: ledfx.devices.filter(({ type }) => types.includes(type)) };
}

/** The types of integrations that can send something to a device of this type. */
export const integrationsFor = (ledfx: LedFx, device: Device) =>
	ledfx.integrationTypes.filter(
		({ id, canAdd }) => canAdd && wledsOf(ledfx, id).types.includes(device.type)
	);

/** A new one sends to the WLEDs that LedFx has. Without any it sends to all in the network. */
export function startOf(ledfx: LedFx): Settings {
	const ids = wledsOf(ledfx, 'wled_audio_sync').devices.map(({ id }) => id);
	return ids.length > 0 ? { send_to: 'chosen', device_ids: ids } : {};
}
