import { expect, test } from 'vitest';
import { newLayer, type Follow, type Layer } from '$lib/builder/look';
import { dropIndex, followSentence, labelWithLayer, layerNames } from './stack';

const types = [
	{ id: 'waves', name: 'Waves', schema: {} },
	{ id: 'solid', name: 'Color', schema: {} }
];
const layer = (type: string, key: string): Layer => ({ ...newLayer(type), key });

test('layers of one type are numbered from the bottom, so a new one on top keeps the others', () => {
	const stack = [layer('waves', 'c'), layer('solid', 'b'), layer('waves', 'a')];
	expect([...layerNames(stack, types)]).toEqual([
		['c', 'Waves 2'],
		['b', 'Color'],
		['a', 'Waves']
	]);
	expect(layerNames([layer('gone', 'x')], types).get('x')).toBe('Layer');
});

test('a name of its own comes before the type’s, and is numbered only when two have it', () => {
	const stack = [
		{ ...layer('waves', 'c'), name: 'Sea' },
		{ ...layer('solid', 'b'), name: 'Sea' },
		layer('waves', 'a')
	];
	expect([...layerNames(stack, types).values()]).toEqual(['Sea 2', 'Sea', 'Waves']);
});

test('a row goes where its middle is dragged to', () => {
	const middles = [20, 60, 100];
	expect(dropIndex(middles, 0, 20)).toBe(0);
	expect(dropIndex(middles, 0, 61)).toBe(1);
	expect(dropIndex(middles, 0, 500)).toBe(2);
	expect(dropIndex(middles, 2, 59)).toBe(1);
	expect(dropIndex(middles, 2, -5)).toBe(0);
});

test('a follow is a sentence', () => {
	const follow: Follow = { follow: 'bass', from: 0.2, to: 1, riseMs: 0, fallMs: 200 };
	expect(followSentence(follow, [{ id: 'bass', name: 'Bass' }])).toBe('follows Bass, 0.2 to 1');
	expect(followSentence(follow, [{ id: 'bass', name: 'Bass' }], 1)).toBe(
		'follows Bass, 20% to 100%'
	);
	expect(followSentence({ ...follow, from: 0.30000000000000004 }, [])).toBe(
		'follows bass, 0.3 to 1'
	);
});

test('a label with a layer’s name fits in what LedFx takes, and tells two layers apart', () => {
	expect(labelWithLayer('Colors', 'Sea')).toBe('Colors of Sea');
	const long = 'A very long name that somebody gave to a layer of an effect'.padEnd(64, '.');
	const [first, second] = [labelWithLayer('Colors', long), labelWithLayer('Colors', `${long} 2`)];
	expect(first).toHaveLength(64);
	expect(second).toHaveLength(64);
	expect(second).not.toBe(first);
	expect(first).toMatch(/^Colors of A very long name/);
});
