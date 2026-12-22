import type { Locator } from '@playwright/test';

/** The colours a preview shows now: red, green, blue and alpha of each LED. */
export const pixels = (preview: Locator) =>
	preview.evaluate((canvas: HTMLCanvasElement) => {
		const { data } = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height);
		return Array.from(data).join();
	});

export const isLit = async (preview: Locator) => /[1-9]\d*,\d+,\d+,255/.test(await pixels(preview));

/** Whether nothing but green shows, and some of it. */
export async function isGreen(preview: Locator) {
	const leds = (await pixels(preview)).match(/\d+,\d+,\d+,\d+/g)!.map((led) => led.split(','));
	return leds.every(([r, , b]) => r === '0' && b === '0') && leds.some(([, g]) => g !== '0');
}
