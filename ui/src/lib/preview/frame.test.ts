import { expect, test } from 'vitest';
import { pixelsIn, readFrame, rearranged, toImage, type Frame } from './frame';

const twoLeds = [255, 0, 10, 0, 128, 20];
/** As LedFx's openapi/ledfx-v2-asyncapi.json describes it: one row of two LEDs, for the id 7. */
const binary = [1, 0, 1, 0, 2, 0, 0, 0, 7, 0, 0, 0, ...twoLeds];

test('reads frames without copying them', () => {
	const { buffer } = new Uint8Array(binary);
	const frame = readFrame(buffer);
	expect(frame).toMatchObject({ rows: 1, columns: 2 });
	expect([...frame!.rgb]).toEqual(twoLeds);
	expect(frame!.rgb.buffer).toBe(buffer);
});

test.each([
	['a header cut short', binary.slice(0, 11)],
	['another kind of message', binary.with(0, 2)],
	['fewer LEDs than it says', binary.slice(0, -3)],
	['no LEDs', binary.slice(0, 12).with(2, 0)]
])('drops a message with %s', (_, bytes) => {
	expect(readFrame(new Uint8Array(bytes).buffer)).toBeNull();
});

test.each([
	['a strip: its width', { rows: 1, columns: 1000 }, 512],
	['a matrix as wide as the room', { rows: 10, columns: 100 }, 16_384],
	['a matrix as high as the room', { rows: 100, columns: 100 }, 16_384],
	['a tall one', { rows: 300, columns: 1 }, 64]
])('asks for as much as shows of %s', (_, light, pixels) => {
	expect(pixelsIn({ width: 400, height: 100 }, light)).toBe(pixels);
	expect(pixelsIn({ width: 395, height: 99 }, light)).toBe(pixels);
});

test('puts the LEDs where they are, with black where there is none', () => {
	const frame = { rows: 1, columns: 3, rgb: new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9]) };
	const placed = rearranged(frame, [2, undefined, 0, 1], 2);
	expect(placed).toMatchObject({ rows: 2, columns: 2 });
	expect([...placed.rgb]).toEqual([7, 8, 9, 0, 0, 0, 1, 2, 3, 4, 5, 6]);
});

/** A frame of greys. */
const greys = (rows: number, columns: number, values: number[]): Frame => ({
	rows,
	columns,
	rgb: new Uint8Array(values.flatMap((value) => [value, value, value]))
});
function drawn(frame: Frame, width: number, height: number) {
	const data = new Uint8ClampedArray(width * height * 4);
	toImage(frame, { width, height, data });
	return [...data];
}

test('makes one opaque picture point of each LED', () => {
	const frame = { rows: 1, columns: 2, rgb: new Uint8Array(twoLeds) };
	expect(drawn(frame, 2, 1)).toEqual([255, 0, 10, 255, 0, 128, 20, 255]);
});

test('shares out the LEDs when there are more than picture points', () => {
	const strip = greys(1, 5, [10, 10, 40, 40, 40]);
	expect(drawn(strip, 2, 1)).toEqual([10, 10, 10, 255, 40, 40, 40, 255]);
	const matrix = greys(2, 4, [10, 10, 20, 20, 10, 10, 20, 20]);
	expect(drawn(matrix, 2, 1)).toEqual([10, 10, 10, 255, 20, 20, 20, 255]);
});

test('one lit LED among many dark ones can still be seen', () => {
	const strip = greys(1, 100, [255, ...Array<number>(99).fill(0)]);
	expect(drawn(strip, 1, 1)[0]).toBeGreaterThan(20);
});
