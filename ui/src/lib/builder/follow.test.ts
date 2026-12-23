import { expect, test } from 'vitest';
import { atSpeed, speedOf, timesOf } from './follow';
import type { Signal } from './signals';

const signal = (id: Signal['id'], fallMs: number) => ({ id, riseMs: 0, fallMs }) as Signal;
const signals = [signal('bass', 200), signal('beat', 0), signal('kick', 300)];

test('a time that is left out is what LedFx says of the source, a given one stays', () => {
	expect(timesOf({ follow: 'kick' }, signals)).toEqual({ riseMs: 0, fallMs: 300 });
	expect(timesOf({ follow: 'bass' }, signals)).toEqual({ riseMs: 0, fallMs: 200 });
	expect(timesOf({ follow: 'beat', fallMs: 50 }, signals)).toEqual({ riseMs: 0, fallMs: 50 });
	expect(timesOf({ follow: 'kick', riseMs: 20, fallMs: 0 }, signals)).toEqual({
		riseMs: 20,
		fallMs: 0
	});
});

test('snappy leaves the times to LedFx, the other speeds give theirs', () => {
	const slow = atSpeed({ follow: 'bass', from: 0, to: 1, value: 0.3 }, 'slow');
	expect(slow).toEqual({ follow: 'bass', from: 0, to: 1, value: 0.3, riseMs: 500, fallMs: 2000 });
	expect(atSpeed(slow, 'snappy')).toEqual({ follow: 'bass', from: 0, to: 1, value: 0.3 });
});

test('the speed of a follow is told by its times, given or not', () => {
	expect(speedOf({ follow: 'kick' }, signals)).toBe('snappy');
	expect(speedOf({ follow: 'kick', riseMs: 0, fallMs: 300 }, signals)).toBe('snappy');
	expect(speedOf({ follow: 'bass', riseMs: 100, fallMs: 600 }, signals)).toBe('smooth');
	expect(speedOf({ follow: 'bass', fallMs: 7 }, signals)).toBeUndefined();
});
