import assert from 'node:assert/strict';
import { test } from 'node:test';
import { longestGap, pulseOf, rateOf, type Recorded, type Recording } from './frames.ts';

/** Everything that came between 0 and toMs. */
const during = (toMs: number, frames: Recorded[]): Recording => ({ frames, fromMs: 0, toMs });
const frame = (atMs: number, level = 0): Recorded => ({ atMs, rgb: Uint8Array.of(level, 0, 0) });

test('how many pictures came a second, and the longest wait', () => {
	const frames = [0, 20, 40, 100].map((atMs) => frame(atMs));
	assert.equal(rateOf(during(100, frames)), 40);
	assert.equal(longestGap(during(100, frames)), 60);
});

test('a light that goes dark, or never comes, has a long wait and few pictures', () => {
	const frames = [0, 20, 40].map((atMs) => frame(atMs));
	assert.equal(longestGap(during(1000, frames)), 960);
	assert.equal(rateOf(during(1000, frames)), 3);
	assert.equal(longestGap(during(1000, [frame(900)])), 900);
	assert.equal(longestGap(during(1000, [])), 1000);
	assert.equal(rateOf(during(1000, [])), 0);
});

test('finds the beat, though pictures come unevenly', () => {
	const frames: Recorded[] = [];
	for (let atMs = 0; atMs < 6000; atMs += 14 + (atMs % 5)) {
		frames.push(frame(atMs, 250 * Math.exp(-(atMs % 500) / 80)));
	}
	assert.ok(Math.abs(pulseOf(during(6000, frames), 300, 800) - 500) <= 10);
});
