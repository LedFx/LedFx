import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { VirtualId } from '$lib/api/types';
import type { Frame } from './frame';
import { Previews, type Pictured, type Wanted } from './previews';

const shelf: Pictured = { light: 'vrt_x' as VirtualId };
const small: Wanted = { maxPixels: 64, fps: 60 };
const frame = (): Frame => ({ rows: 1, columns: 1, rgb: new Uint8Array(3) });

/** What the browser would call before it draws the next time. */
let waiting: (() => void)[] = [];
const screenDraws = () => waiting.splice(0).forEach((draw) => draw());
beforeEach(() => {
	waiting = [];
	vi.stubGlobal('requestAnimationFrame', (draw: () => void) => waiting.push(draw));
});
afterEach(() => vi.unstubAllGlobals());

function setUp() {
	const stop = vi.fn();
	const listeners: ((frame: Frame) => void)[] = [];
	const onFrame = vi.fn((_: Pictured, __: Wanted, listener: (frame: Frame) => void) => {
		listeners.push(listener);
		return stop;
	});
	const send = (sent = frame()) => listeners.at(-1)!(sent);
	return { previews: new Previews({ onFrame }), onFrame, stop, send };
}

test('watchers of one light at one size share its pictures, until the last of them stops', () => {
	const { previews, onFrame, stop, send } = setUp();
	const [first, second] = [vi.fn(), vi.fn()];
	const stopFirst = previews.watch(shelf, small, first);
	const stopSecond = previews.watch(shelf, { ...small }, second);
	send();
	screenDraws();
	expect(onFrame).toHaveBeenCalledOnce();
	expect(first).toHaveBeenCalledOnce();
	expect(second).toHaveBeenCalledOnce();
	stopFirst();
	expect(stop).not.toHaveBeenCalled();
	stopSecond();
	stopSecond();
	expect(stop).toHaveBeenCalledOnce();
});

test('another size of the same light is asked for by itself', () => {
	const { previews, onFrame, send } = setUp();
	const [little, large] = [vi.fn(), vi.fn()];
	previews.watch(shelf, small, little);
	previews.watch(shelf, { ...small, maxPixels: 4096 }, large);
	expect(onFrame).toHaveBeenCalledTimes(2);
	send();
	screenDraws();
	expect(large).toHaveBeenCalledOnce();
	expect(little).not.toHaveBeenCalled();
});

test('a new watcher gets the last picture at once', () => {
	const { previews, send } = setUp();
	previews.watch(shelf, small, () => {});
	send();
	screenDraws();
	const late = vi.fn();
	previews.watch(shelf, small, late);
	expect(late).toHaveBeenCalledOnce();
});

test('shows only the newest picture, once each time the screen draws', () => {
	const { previews, send } = setUp();
	const watcher = vi.fn();
	previews.watch(shelf, small, watcher);
	const newer = frame();
	send();
	send(newer);
	expect(waiting).toHaveLength(1);
	screenDraws();
	expect(watcher).toHaveBeenCalledOnce();
	expect(watcher.mock.lastCall![0]).toBe(newer);
	send();
	screenDraws();
	expect(watcher).toHaveBeenCalledTimes(2);
});

test('nothing is drawn for a light that nobody watches any more', () => {
	const { previews, send } = setUp();
	const watcher = vi.fn();
	const stop = previews.watch(shelf, small, watcher);
	send();
	stop();
	screenDraws();
	expect(watcher).not.toHaveBeenCalled();
});
