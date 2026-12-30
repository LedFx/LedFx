import { BINARY_LAYOUTS } from '$lib/api/generated/live-messages';
import { isKind } from '$lib/api/live-socket';

/** One picture of a light: rows × columns of RGB, row by row. */
export interface Frame {
	rows: number;
	columns: number;
	rgb: Uint8Array<ArrayBuffer>;
}

/** The frame in a binary message, or null when this isn't one. It uses the message's own memory. */
export function readFrame(message: ArrayBuffer): Frame | null {
	if (!isKind('PreviewFrame', message)) return null;
	const at = BINARY_LAYOUTS.PreviewFrame;
	const header = new DataView(message);
	const rows = header.getUint16(at.rows, true);
	const columns = header.getUint16(at.columns, true);
	const rgb = new Uint8Array(message, at.data);
	return rgb.length > 0 && rgb.length === rows * columns * 3 ? { rows, columns, rgb } : null;
}

/** The same picture with its LEDs in other places: for each place, which LED of the frame it has. */
export function rearranged(
	{ rgb }: Frame,
	leds: readonly (number | undefined)[],
	rows: number
): Frame {
	const placed = new Uint8Array(leds.length * 3); // black where there is no LED
	leds.forEach((led, place) => {
		if (led !== undefined) placed.set(rgb.subarray(led * 3, led * 3 + 3), place * 3);
	});
	return { rows, columns: leds.length / rows, rgb: placed };
}

interface Room {
	width: number;
	height: number;
}

/**
 * The most LEDs that a picture of the light can show in that room. It is a power of two, so that a
 * window that gets larger bit by bit doesn't ask LedFx for another size each time.
 */
export function pixelsIn(
	{ width, height }: Room,
	light: { rows: number; columns: number }
): number {
	const scale = Math.min(width / light.columns, height / light.rows);
	const shown = light.rows === 1 ? width : light.rows * light.columns * scale ** 2;
	return 2 ** Math.ceil(Math.log2(Math.max(shown, 1)));
}

/** Draws the frames of a light into a canvas. CSS makes it as large as it is shown. */
export class Painter {
	#canvas: HTMLCanvasElement;
	#context: CanvasRenderingContext2D | null;
	#image: ImageData | undefined;

	constructor(canvas: HTMLCanvasElement) {
		this.#canvas = canvas;
		this.#context = canvas.getContext('2d');
	}

	/**
	 * One canvas pixel per LED, but no more than there is room for: the screen can't show them, and a
	 * canvas can't be as wide as a very long strip.
	 */
	paint(frame: Frame, room: Room): void {
		const width = Math.min(frame.columns, room.width);
		const height = Math.min(frame.rows, room.height);
		if (!this.#context || width < 1 || height < 1) return;
		if (this.#image?.width !== width || this.#image.height !== height) {
			this.#canvas.width = width;
			this.#canvas.height = height;
			this.#image = this.#context.createImageData(width, height);
		}
		toImage(frame, this.#image);
		this.#context.putImageData(this.#image, 0, 0);
	}
}

/** Fills a picture with at most as many points as the frame has LEDs, in both directions. */
export function toImage(
	{ rows, columns, rgb }: Frame,
	{ width, height, data }: Pick<ImageData, 'width' | 'height' | 'data'>
): void {
	// Four bytes at once. Every device with a browser has the lowest byte first: alpha, blue, green, red.
	const points = new Uint32Array(data.buffer);
	if (width === columns && height === rows) {
		for (let led = 0, i = 0; led < points.length; led++, i += 3) {
			points[led] = 0xff000000 | (rgb[i + 2]! << 16) | (rgb[i + 1]! << 8) | rgb[i]!;
		}
		return;
	}
	for (let y = 0; y < height; y++) {
		const top = Math.floor((y * rows) / height);
		const bottom = Math.floor(((y + 1) * rows) / height);
		for (let x = 0; x < width; x++) {
			const left = Math.floor((x * columns) / width);
			const right = Math.floor(((x + 1) * columns) / width);
			let red = 0;
			let green = 0;
			let blue = 0;
			for (let row = top; row < bottom; row++) {
				const end = (row * columns + right) * 3;
				for (let i = (row * columns + left) * 3; i < end; i += 3) {
					red += rgb[i]! ** 2;
					green += rgb[i + 1]! ** 2;
					blue += rgb[i + 2]! ** 2;
				}
			}
			// Mean of the squares: closer to how light adds up, so that a few lit LEDs don't vanish.
			const leds = (bottom - top) * (right - left);
			points[y * width + x] =
				0xff000000 |
				(Math.sqrt(blue / leds) << 16) |
				(Math.sqrt(green / leds) << 8) |
				Math.sqrt(red / leds);
		}
	}
}

/** The light that a picture throws around it needs few points: CSS blurs it. */
const GLOW = 48;
export function paintGlow(glow: HTMLCanvasElement, picture: HTMLCanvasElement): void {
	const width = Math.min(picture.width, GLOW);
	const height = Math.min(picture.height, GLOW);
	if (glow.width !== width) glow.width = width;
	if (glow.height !== height) glow.height = height;
	glow.getContext('2d')?.drawImage(picture, 0, 0, width, height);
}
