// Universes of DMX channels. Three channels are a pixel, and no pixel is split over two universes:
// 170 of them fit in the 512 channels of one.
import type { Lights } from '../lights.ts';

const PIXELS = 170;

/** universe: counted from 0. */
export function showUniverse(lights: Lights, name: string, universe: number, data: Buffer): void {
	const pixels = Math.min(PIXELS, Math.floor(data.length / 3));
	lights.show(name, universe * PIXELS, data.subarray(0, pixels * 3));
}
