import { expect, test } from 'vitest';
import { colorAt, formatGradient, hexOf, parseGradient, widestGap } from './gradient';

const DANCEFLOOR =
	'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(255, 0, 178) 50%, rgb(0, 0, 255) 100%)';

test('a gradient of LedFx stays the same when nothing is edited', () => {
	expect(formatGradient(parseGradient(DANCEFLOOR)!)).toBe(DANCEFLOOR);
});

test('spreads stops without a place, and reads other ways to write colors', () => {
	expect(parseGradient('linear-gradient(to right, #F00, #00ff00ff, rgba(0, 0, 255, 0.5))')).toEqual(
		[
			{ color: '#ff0000', at: 0 },
			{ color: '#00ff00', at: 50 },
			{ color: '#0000ff', at: 100 }
		]
	);
});

test.each(['', '#ff0000', 'radial-gradient(#f00, #00f)', 'linear-gradient(red, blue)', 'Rainbow'])(
	'"%s" is not a gradient it can edit',
	(css) => expect(parseGradient(css)).toBeUndefined()
);

test('writes stops in the order of their places', () => {
	expect(
		formatGradient([
			{ color: '#0000ff', at: 80 },
			{ color: '#ff0000', at: 20 }
		])
	).toBe('linear-gradient(90deg, rgb(255, 0, 0) 20%, rgb(0, 0, 255) 80%)');
});

test('a place can be part of a percent, and is read as it was written', () => {
	const at = (place: number) =>
		parseGradient(formatGradient([0, place, 100].map((at) => ({ color: '#ff0000', at }))))![1]!.at;
	expect([66.6, 0.0000001, 99.99].map(at)).toEqual([66.6, 0, 99.99]);
});

test('knows the color between two stops, and beyond the last one', () => {
	const stops = parseGradient('linear-gradient(90deg, #000000 0%, #ff0000 50%)')!;
	expect(colorAt(stops, 25)).toBe('#800000');
	expect(colorAt(stops, 90)).toBe('#ff0000');
	expect(widestGap(parseGradient(DANCEFLOOR)!)).toBe(25);
});

test('reads colors', () => {
	expect(hexOf('#ABC')).toBe('#aabbcc');
	expect(hexOf('rgb(255, 128, 0)')).toBe('#ff8000');
	expect(hexOf('orange')).toBeUndefined();
});
