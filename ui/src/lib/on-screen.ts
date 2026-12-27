// A light that is only on the screen, for somebody who has no LEDs at hand. For LedFx it is one like any
// other, on a device that sends nothing.
import type { Device, Virtual, VirtualId } from './api/types';
import { m } from './paraglide/messages.js';
import type { LedFx } from './state/ledfx.svelte';
import { freeName } from './text';

const TYPE = 'dummy';
/** As a short strip has. */
const LEDS = 100;

export const isReal = ({ type }: Device) => type !== TYPE;

/** The device of a light that is only on the screen, as long as there are no LEDs besides. */
export function onScreenOnly(ledfx: LedFx, light: Virtual): Device | undefined {
	if (ledfx.devices.some(isReal)) return undefined;
	return ledfx.devices.find(({ id }) => id === light.device_id);
}

/** Adds one and starts an effect on it: one that moves with the sound, or by itself. */
export async function addOnScreen(ledfx: LedFx, hasSound: boolean): Promise<VirtualId> {
	const name = freeName(
		m.on_screen_name(),
		ledfx.devices.map(({ name }) => name)
	);
	const { light } = await ledfx.api.addDevice(TYPE, { name, pixel_count: LEDS });
	await ledfx.api.startEffect({ light: light! }, hasSound ? 'energy' : 'rainbow');
	return light!;
}
