import { expect, test } from 'vitest';
import { asTime, positionAt } from './progress';

const playing = { position: 10_000, isPlaying: true, readAt: 500 };

test('goes on while it plays, and stands still while it is paused', () => {
	expect(positionAt(playing, 2500)).toBe(12_000);
	expect(positionAt({ ...playing, isPlaying: false }, 2500)).toBe(10_000);
});

test('stays between where it was and its end', () => {
	expect(positionAt(playing, 400)).toBe(10_000);
	expect(positionAt({ ...playing, duration: 11_000 }, 2500)).toBe(11_000);
});

test('writes a time as players do', () => {
	expect([0, 9999, 65_000, 754_000, 3_725_000].map(asTime)).toEqual([
		'0:00',
		'0:09',
		'1:05',
		'12:34',
		'1:02:05'
	]);
});
