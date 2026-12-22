import { expect, test } from 'vitest';
import { colorAt, formatGradient, hexOf, parseGradient, widestGap } from './gradient';

const DANCEFLOOR =
	'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(255, 0, 178) 50%, rgb(0, 0, 255) 100%)';

test('a gradient of LedFx stays the same when nothing is edited', () => {
	expect(formatGradient(parseGradient(DANCEFLOOR)!)).toBe(DANCEFLOOR);
});

test('spreads stops without a place, and reads other ways to write colours', () => {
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

test('knows the colour between two stops, and beyond the last one', () => {
	const stops = parseGradient('linear-gradient(90deg, #000000 0%, #ff0000 50%)')!;
	expect(colorAt(stops, 25)).toBe('#800000');
	expect(colorAt(stops, 90)).toBe('#ff0000');
	expect(widestGap(parseGradient(DANCEFLOOR)!)).toBe(25);
});

test('reads colours', () => {
	expect(hexOf('#ABC')).toBe('#aabbcc');
	expect(hexOf('rgb(255, 128, 0)')).toBe('#ff8000');
	expect(hexOf('orange')).toBeUndefined();
});
