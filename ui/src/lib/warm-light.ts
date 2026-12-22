import type { Virtual, VirtualId } from './api/types';

/** Like a candle, and not bright: it is on when nobody plays anything. */
export const WARM_LIGHT = {
	type: 'single_color',
	config: { color: '#ff8a2b', brightness: 0.35 }
};

/**
 * The lights that show it: each device's own light, as those never share LEDs. Only of devices that
 * a light uses now, so that a room that is off stays off. With none on, of all.
 */
export function warmLights(lights: readonly Virtual[]): VirtualId[] {
	const inUse = new Set(
		lights
			.filter(({ active }) => active)
			.flatMap(({ segments }) => segments.map((part): string => part.device_id))
	);
	const own = lights.filter(({ device_id }) => device_id !== null);
	const used = own.filter(({ device_id }) => inUse.has(device_id!));
	return (used.length > 0 ? used : own).map(({ id }) => id);
}
