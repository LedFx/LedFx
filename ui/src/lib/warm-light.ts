import { GAP, type Virtual, type VirtualId } from './api/types';

/** Like a candle, and not bright: it is on when nobody plays anything. */
export const WARM_LIGHT = {
	type: 'single_color',
	config: { color: '#ff8a2b', brightness: 0.35 }
};

/**
 * The lights that show it: each device's own light, as those never share LEDs. One that somebody
 * laid over other devices too is left out. Only of devices that a light uses now, so that a room
 * that is off stays off. With none on, of all.
 */
export function warmLights(lights: readonly Virtual[]): VirtualId[] {
	const inUse = new Set(
		lights
			.filter(({ active }) => active)
			.flatMap(({ segments }) => segments.map((part): string => part.device_id))
	);
	return lights
		.filter(
			({ device_id, segments }) =>
				device_id !== null &&
				(inUse.size === 0 || inUse.has(device_id)) &&
				segments.every((part) => part.device_id === device_id || part.device_id === GAP)
		)
		.map(({ id }) => id);
}
