import { withUnit } from '$lib/schema/percent';
import { expect, test } from 'vitest';
import { newLayer, type Follow, type Layer } from '$lib/builder/look';
import { dropIndex, followSentence, labelWithLayer, layerNames } from './stack';
import { m } from '$lib/paraglide/messages.js';

const types = [
	{ id: 'waves', name: 'Waves', schema: {} },
	{ id: 'solid', name: 'Color', schema: {} }
];
const layer = (type: string, key: string): Layer => ({ ...newLayer(type), key });
const namesOf = (layers: readonly Layer[]) =>
	layerNames(layers, types, (type) => ({ smoke2d: 'Smoke' })[type] ?? type);

test('layers of one type are numbered from the bottom, so a new one on top keeps the others', () => {
	const stack = [layer('waves', 'c'), layer('solid', 'b'), layer('waves', 'a')];
	expect([...namesOf(stack)]).toEqual([
		['c', m.stack_layer_numbered({ name: 'Waves', number: 2 })],
		['b', 'Color'],
		['a', 'Waves']
	]);
	expect(namesOf([layer('gone', 'x')]).get('x')).toBe(m.stack_layer());
});

test('a name of its own comes before the type’s, and is numbered only when two have it', () => {
	const stack = [
		{ ...layer('waves', 'c'), name: 'Sea' },
		{ ...layer('solid', 'b'), name: 'Sea' },
		layer('waves', 'a')
	];
	expect([...namesOf(stack).values()]).toEqual([
		m.stack_layer_numbered({ name: 'Sea', number: 2 }),
		'Sea',
		'Waves'
	]);
});

test('a layer with one of LedFx’s effects is called like it', () => {
	const smoke = { ...layer('effect', 'a'), effect: { type: 'smoke2d' } };
	expect([...namesOf([{ ...smoke, key: 'b' }, smoke]).values()]).toEqual([
		m.stack_layer_numbered({ name: 'Smoke', number: 2 }),
		'Smoke'
	]);
	expect(namesOf([{ ...smoke, name: 'Fog' }]).get('a')).toBe('Fog');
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
	expect(followSentence(follow, [{ id: 'bass', name: 'Bass' }])).toBe(
		m.stack_follows({ signal: 'Bass', from: '0.2', to: '1' })
	);
	expect(followSentence(follow, [{ id: 'bass', name: 'Bass' }], 1)).toBe(
		m.stack_follows({ signal: 'Bass', from: withUnit('20', 1), to: withUnit('100', 1) })
	);
	expect(followSentence({ ...follow, from: 0.30000000000000004 }, [])).toBe(
		m.stack_follows({ signal: 'bass', from: '0.3', to: '1' })
	);
});

test('a label with a layer’s name fits in what LedFx takes, and tells two layers apart', () => {
	expect(labelWithLayer('Colors', 'Sea')).toBe(
		m.stack_label_with_layer({ setting: 'Colors', layer: 'Sea' })
	);
	expect(labelWithLayer('Colors', 'Sea', true)).toBe(
		m.stack_label_with_mask({ setting: 'Colors', layer: 'Sea' })
	);
	const long = 'A very long name that somebody gave to a layer of an effect'.padEnd(64, '.');
	const [first, second] = [labelWithLayer('Colors', long), labelWithLayer('Colors', `${long} 2`)];
	expect(first).toHaveLength(64);
	expect(second).toHaveLength(64);
	expect(second).not.toBe(first);
	expect(first).toContain('A very long name');
});
