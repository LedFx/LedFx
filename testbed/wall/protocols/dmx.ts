// Universes of DMX channels. Three channels are a pixel, and no pixel is split over two universes:
// 170 of them fit in the 512 channels of one.
import type { Lights } from '../lights.ts';

const PIXELS = 170;

/**
 * For pictures in several packets that nothing ends: says of the number of each packet whether a new
 * picture begins with it. The numbers go up within one, from wherever the sender starts.
 */
export function newPictures(): (number: number) => boolean {
	let last = Infinity;
	return (number) => {
		const isNew = number <= last;
		last = number;
		return isNew;
	};
}

/** universe: counted from 0. */
export function showUniverse(lights: Lights, name: string, universe: number, data: Buffer): void {
	const pixels = Math.min(PIXELS, Math.floor(data.length / 3));
	lights.show(name, universe * PIXELS, data.subarray(0, pixels * 3));
}
