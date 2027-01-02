import { expect, test } from 'vitest';
import { Finder, isInTheWay, rangeOf, shareOf } from './osc';

/** What LedFx says it heard, newest first: each message, when (in seconds) and how often. */
const heard = (...all: [message: string, at: number, times: number][]) =>
	all.map(([message, at, times]) => ({ message, at: at * 1000, times }));

test('finds the button that somebody presses, among what comes by itself', () => {
	const finder = new Finder();
	expect(finder.used(heard(['/clock', 10, 90], ['/push1', 3, 1]))).toBeUndefined();
	expect(finder.used(heard(['/clock', 10.5, 91], ['/push1', 3, 1]))).toBeUndefined();
	expect(finder.used(heard(['/clock', 11, 92], ['/push1', 10.9, 2]))).toBe('/push1');
	expect(finder.byThemselves).toEqual(['/clock']);
});

test('a button that was never pressed before counts, and nothing that was there at first', () => {
	const finder = new Finder();
	expect(finder.used(heard(['/push1', 3, 1]))).toBeUndefined();
	expect(finder.used(heard(['/push2', 4, 1], ['/push1', 3, 1]))).toBe('/push2');
	expect(finder.used(heard(['/push2', 4, 1], ['/push1', 3, 1]))).toBeUndefined();
});

test('a fader that is still moving is found once, and does not come by itself', () => {
	const finder = new Finder();
	finder.used([]);
	expect(finder.used(heard(['/fader', 1, 1]))).toBe('/fader');
	expect(finder.used(heard(['/fader', 1.1, 9]))).toBeUndefined();
	expect(finder.byThemselves).toEqual([]);
	expect(finder.used(heard(['/fader', 5, 10]))).toBe('/fader');
});

test('of two that come at once, the first one counts', () => {
	const finder = new Finder();
	finder.used([]);
	expect(finder.used(heard(['/second', 1.02, 1], ['/first', 1, 1]))).toBe('/first');
});

test('the range is the smallest usual one that holds what came', () => {
	const full = (high: number) => rangeOf(0, high).atTop;
	expect([0, 0.4, 1, 1.5, 100, 101, 127, 128, 255, 1000].map(full)).toEqual([
		1, 1, 1, 100, 100, 127, 127, 255, 255, 1000
	]);
	expect(rangeOf(0.3, 0.4)).toEqual({ atBottom: 0, atTop: 1 });
	expect(rangeOf(-60, 0)).toEqual({ atBottom: -60, atTop: 0 });
	// Dark and full can't be the same number.
	expect(rangeOf(-3, -3)).toEqual({ atBottom: -3, atTop: 1 });
});

test('a value is a share of the range, also of one that is upside down', () => {
	expect(shareOf(50, { atBottom: 0, atTop: 100 })).toBe(0.5);
	expect(shareOf(25, { atBottom: 100, atTop: 0 })).toBe(0.75);
	expect(shareOf(300, { atBottom: 0, atTop: 100 })).toBe(1);
});

test('a fader can do several things, and a button one', () => {
	const brightness = { does: 'brightness', light: null } as const;
	const speed = { does: 'slider', light: 'x', slider: { setting: 'speed', effect: null } } as const;
	const scene = { does: 'scene', light: null } as const;
	const notChosen = { light: null };
	expect(isInTheWay(brightness, brightness)).toBe(true);
	expect(isInTheWay(speed, { ...speed })).toBe(true);
	expect(isInTheWay(scene, brightness)).toBe(true);
	expect(isInTheWay(speed, scene)).toBe(true);
	expect(isInTheWay(notChosen, scene)).toBe(true);
	expect(isInTheWay(notChosen, speed)).toBe(false);
	expect(isInTheWay(brightness, speed)).toBe(false);
	expect(isInTheWay(brightness, { ...brightness, light: 'x' })).toBe(false);
	expect(isInTheWay(speed, { ...speed, slider: { setting: 'blur', effect: null } })).toBe(false);
	expect(isInTheWay(speed, { ...speed, slider: { setting: 'speed', effect: 'scan' } })).toBe(false);
});
