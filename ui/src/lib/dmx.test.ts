import { expect, test } from 'vitest';
import { atRest, channelsFrom, moved, valuesOf } from './dmx';

test('finds the channel that goes up most, and says where it is', () => {
	const rest = { 0: [0, 200, 10], 3: [0, 0] };
	expect(moved(rest, { 0: [0, 200, 10], 3: [0, 255] })).toEqual({ universe: 3, channel: 2 });
	expect(moved(rest, { 0: [120, 200, 255], 3: [0, 0] })).toEqual({ universe: 0, channel: 3 });
});

test('a small move, one down, and a universe that is new say nothing', () => {
	expect(moved({ 0: [0, 200] }, { 0: [30, 0] })).toBeUndefined();
	expect(moved({}, { 1: [255] })).toBeUndefined();
});

test('a channel that the desk did not send before started at nothing', () => {
	expect(moved({ 0: [] }, { 0: [0, 255] })).toEqual({ universe: 0, channel: 2 });
});

test('a button that was down can be found once it was let go', () => {
	let rest = atRest({}, { 0: [255] });
	expect(moved(rest, { 0: [255] })).toBeUndefined();
	rest = atRest(rest, { 0: [0] });
	rest = atRest(rest, { 0: [255] });
	expect(moved(rest, { 0: [255] })).toEqual({ universe: 0, channel: 1 });
});

test('the channels of a lamp follow each other', () => {
	expect(channelsFrom(5, 'press')).toEqual([5]);
	expect(channelsFrom(5, 'wash')).toEqual([5, 6, 7, 8]);
});

test('files what LedFx sends under the number of each universe', () => {
	expect(valuesOf([{ universe: 3, values: [1, 2] }])).toEqual({ 3: [1, 2] });
	expect(valuesOf([])).toEqual({});
});
