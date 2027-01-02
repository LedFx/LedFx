import { expect, test } from 'vitest';
import {
	add,
	chooseMainGradient,
	closeDial,
	duplicate,
	follow,
	hasDial,
	labelDial,
	labelOfDial,
	move,
	newLayer,
	newMask,
	openDial,
	placeOfDial,
	remove,
	renameLayer,
	restore,
	setEffect,
	setFormula,
	setHidden,
	setInvertMask,
	setMask,
	setMode,
	setParam,
	unfollow,
	unsetParam,
	withDials,
	type Dial,
	type Look,
	type Place
} from './look';

const waves = newLayer('waves', { width: 0.3 });
const night = newLayer('solid', { color: '#000040' });
const look: Look = { name: 'Bass wave', layers: [waves, night], dials: [] };
const width = { key: waves.key, part: 'params', name: 'width' } as const;
const opacity = { key: waves.key, part: 'layer', name: 'opacity' } as const;
const types = ({ layers }: Look) => layers.map(({ type }) => type);
const widthOf = (value: Look) => value.layers[0]!.params.width;

test('a new layer has ids that LedFx takes, and leaves the rest to it', () => {
	const fade = newMask('shape');
	const ids = [waves.key, waves.node, night.key, night.node, fade.key];
	expect(new Set(ids).size).toBe(ids.length);
	for (const id of ids) expect(id).toMatch(/^[a-zA-Z0-9_-]{1,32}$/);
	expect(Object.keys(waves).sort()).toEqual(['key', 'node', 'params', 'type']);
});

test('adds above the chosen layer, or on top', () => {
	const sparks = newLayer('sparks');
	expect(types(add(look, sparks))).toEqual(['sparks', 'waves', 'solid']);
	expect(types(add(look, sparks, night.key))).toEqual(['waves', 'sparks', 'solid']);
	expect(types(look)).toEqual(['waves', 'solid']);
});

test('removes a layer and leaves the others as they are', () => {
	const next = remove(look, waves.key);
	expect(types(next)).toEqual(['solid']);
	expect(next.layers[0]).toBe(night);
});

test('duplicates a layer above itself, with ids of its own', () => {
	const masked = setMask(look, night.key, newMask('shape'));
	const next = duplicate(masked, night.key);
	const [, copy, original] = next.layers;
	expect(original).toBe(masked.layers[1]);
	expect(copy!.key).not.toBe(original!.key);
	expect(copy!.node).not.toBe(original!.node);
	expect(copy!.mask!.key).not.toBe(original!.mask!.key);
	expect(copy).toMatchObject({ type: 'solid', params: original!.params });
});

test('moves a layer up and down, and no further than the ends', () => {
	expect(types(move(look, night.key, -1))).toEqual(['solid', 'waves']);
	expect(types(move(look, waves.key, 1))).toEqual(['solid', 'waves']);
	expect(move(look, waves.key, -1)).toBe(look);
	expect(move(look, night.key, 1)).toBe(look);
});

test('a change makes a new layer of the changed one only', () => {
	const next = setParam(look, width, 0.5);
	expect(widthOf(next)).toBe(0.5);
	expect(next.layers[1]).toBe(night);
	expect(waves.params.width).toBe(0.3);
});

test('what changes nothing gives the same look back', () => {
	expect(setParam(look, width, 0.3)).toBe(look);
	expect(setParam(look, opacity, 1)).toBe(look);
	expect(setHidden(look, waves.key, false)).toBe(look);
	expect(setInvertMask(look, waves.key, false)).toBe(look);
	expect(setMode(look, waves.key, 'normal')).toBe(look);
	expect(setMask(look, waves.key, undefined)).toBe(look);
	expect(unsetParam(look, opacity)).toBe(look);
	expect(remove(look, 'gone')).toBe(look);
	expect(duplicate(look, 'gone')).toBe(look);
});

test('hides, shows and mixes', () => {
	expect(setHidden(look, waves.key, true).layers[0]!.hidden).toBe(true);
	expect(setMode(look, waves.key, 'add').layers[0]!.mode).toBe('add');
	expect(setInvertMask(look, waves.key, true).layers[0]!.invertMask).toBe(true);
	expect(setParam(look, opacity, 0.4).layers[0]!.opacity).toBe(0.4);
});

test('sets a mask, changes its settings and removes it', () => {
	const masked = setMask(look, waves.key, newMask('shape', { size: 1 }));
	const size = { key: waves.key, part: 'mask', name: 'size' } as const;
	const next = setParam(masked, size, 2);
	expect(next.layers[0]!.mask!.params).toEqual({ size: 2 });
	expect(next.layers[0]!.mask!.key).toBe(masked.layers[0]!.mask!.key);
	expect(setMask(next, waves.key, undefined).layers[0]).not.toHaveProperty('mask');
	expect(setParam(look, size, 2)).toBe(look);
});

test('a follow leaves the times to LedFx and keeps the value from before', () => {
	const following = follow(look, width, 'bass', 0.2, 1);
	expect(widthOf(following)).toEqual({ follow: 'bass', from: 0.2, to: 1, value: 0.3 });
	const other = follow(following, width, 'kick', 0, 1);
	expect(widthOf(other)).toEqual({ follow: 'kick', from: 0, to: 1, value: 0.3 });
	expect(widthOf(unfollow(other, width))).toBe(0.3);
});

test('a formula keeps it too', () => {
	const formula = setFormula(follow(look, width, 'bass', 0, 1), width, 'bass * 2');
	expect(widthOf(formula)).toEqual({ formula: 'bass * 2', value: 0.3 });
	expect(widthOf(unfollow(formula, width))).toBe(0.3);
});

test('the opacity that was left to LedFx was 1', () => {
	const following = follow(look, opacity, 'kick', 0, 1);
	expect(unfollow(following, opacity).layers[0]!.opacity).toBe(1);
});

test('without a value from before, stopping goes to the middle, in the setting its steps', () => {
	const bare = (from: number, to: number) => setParam(look, width, { follow: 'bass', from, to });
	expect(widthOf(unfollow(bare(0.2, 1), width))).toBe(0.6);
	expect(widthOf(unfollow(bare(1, 10), width, 1))).toBe(6);
	expect(widthOf(unfollow(bare(0.1, 0.2), width))).toBe(0.15);
});

test('nothing to stop: a still value, or a formula with no value from before', () => {
	expect(unfollow(look, width)).toBe(look);
	const formula = setParam(look, width, { formula: 'bass * 2' });
	expect(unfollow(formula, width)).toBe(formula);
	// LedFx also takes one that says so itself.
	const none = setParam(look, width, { formula: 'bass * 2', value: null });
	expect(unfollow(none, width)).toBe(none);
	const follows = setParam(look, width, { follow: 'bass', from: 0, to: 1, value: null });
	expect(widthOf(unfollow(follows, width))).toBe(0.5);
});

/** As a saved effect has it. */
function savedDial(value: Look, place: Place, label: string, end?: Dial['end']): Look {
	const layer = value.layers.find(({ key }) => key === place.key)!;
	const node = { params: layer.key, mask: layer.mask?.key ?? '', layer: layer.node }[place.part];
	const dial = { id: label.toLowerCase(), node, param: place.name, ...(end && { end }), label };
	return { ...value, dials: [...value.dials, dial] };
}
const open = savedDial(look, width, 'Width');
const dial = open.dials[0]!;

test.each<[string, (value: Look) => Look]>([
	['the layer goes', (value) => remove(value, waves.key)],
	['the setting goes', (value) => unsetParam(value, width)],
	['it gets a formula', (value) => setFormula(value, width, 'bass')]
])('a dial goes when %s', (_, change) => {
	expect(change(open).dials).toEqual([]);
});

test('the dials of a mask go with it, and those of an end with the follow', () => {
	const masked = setMask(look, waves.key, newMask('shape', { size: 1 }));
	const size = { key: waves.key, part: 'mask', name: 'size' } as const;
	const onMask = savedDial(masked, size, 'Size');
	expect(setMask(onMask, waves.key, newMask('noise')).dials).toEqual([]);
	const ends = savedDial(follow(look, width, 'bass', 0, 1), width, 'Most', 'to');
	expect(follow(ends, width, 'kick', 0, 1).dials).toBe(ends.dials);
	expect(setFormula(ends, width, 'bass').dials).toEqual([]);
});

test('a dial stays when its setting starts to follow: it opens the value at loud', () => {
	const following = follow(open, width, 'bass', 0, 0.3);
	expect(following.dials).toEqual([{ ...dial, end: 'to' }]);
});

test('and when it stops, the setting has one dial again', () => {
	const following = follow(look, width, 'bass', 0, 1);
	const ends = savedDial(savedDial(following, width, 'Least', 'from'), width, 'Most', 'to');
	const two = savedDial(ends, opacity, 'Strength');
	const stopped = unfollow(two, width);
	const [least, , strength] = two.dials;
	expect(stopped.dials).toEqual([
		{ id: least!.id, node: waves.key, param: 'width', label: 'Least' },
		strength
	]);
});

test('a removed layer comes back to its place with its dials, and later changes stay', () => {
	const sparks = newLayer('sparks', { rate: 1 });
	const three = add(look, sparks, night.key);
	const rate = { key: sparks.key, part: 'params', name: 'rate' } as const;
	const color = { key: night.key, part: 'params', name: 'color' } as const;
	const before = savedDial(savedDial(savedDial(three, width, 'A'), rate, 'B'), color, 'C');
	const removed = remove(before, sparks.key);
	const later = savedDial(setParam(removed, width, 0.9), opacity, 'D');
	const back = restore(later, before, sparks.key);
	expect(types(back)).toEqual(['waves', 'sparks', 'solid']);
	expect(back.dials.map(({ label }) => label)).toEqual(['A', 'B', 'C', 'D']);
	expect(widthOf(back)).toBe(0.9);
	expect(restore(back, before, sparks.key)).toBe(back);
});

test('it comes back under what was above it, when what was below has gone', () => {
	const three = add(look, newLayer('sparks'), night.key);
	const [, sparks] = three.layers;
	const without = remove(remove(three, sparks!.key), night.key);
	expect(types(restore(add(without, newLayer('noise')), three, sparks!.key))).toEqual([
		'noise',
		'waves',
		'sparks'
	]);
});

test('a layer takes a name of its own, and an empty one goes back', () => {
	const named = renameLayer(look, waves.key, '  Sea ');
	expect(named.layers[0]!.name).toBe('Sea');
	expect(renameLayer(named, waves.key, '').layers[0]).not.toHaveProperty('name');
	expect(renameLayer(look, waves.key, ' ')).toBe(look);
	expect(renameLayer(named, waves.key, 'Sea')).toBe(named);
});

test('other dials stay, and a new value leaves the dial', () => {
	expect(setParam(open, width, 0.9).dials).toBe(open.dials);
	expect(remove(open, night.key).dials).toBe(open.dials);
	expect(duplicate(open, waves.key).dials).toBe(open.dials);
});

test('takes the values that its dials have on a light', () => {
	const mode = { key: waves.key, part: 'layer', name: 'mode' as 'opacity' } as const;
	const cutoff = { key: waves.key, part: 'layer', name: 'mask_cutoff' as 'opacity' } as const;
	const mixing = savedDial(savedDial(open, opacity, 'Strength'), mode, 'Mix');
	const dials = savedDial(mixing, cutoff, 'Edge');
	const next = withDials(dials, { width: 0.9, strength: 0.5, mix: 'add', edge: 0.4, gone: 1 });
	expect(widthOf(next)).toBe(0.9);
	expect(next.layers[0]).toMatchObject({ opacity: 0.5, mode: 'add', maskCutoff: 0.4 });
	expect(next.dials).toBe(dials.dials);
	expect(withDials(dials, {})).toBe(dials);
	const ends = savedDial(follow(look, width, 'bass', 0, 1), width, 'Most', 'to');
	expect(widthOf(withDials(ends, { most: 0.6 }))).toMatchObject({ from: 0, to: 0.6, value: 0.3 });
});

test('a setting is opened with an id that LedFx takes, and closed again', () => {
	const opened = openDial(look, width);
	expect(opened.dials).toEqual([
		{ id: expect.stringMatching(/^[a-z][a-z0-9_]{0,31}$/), node: waves.key, param: 'width' }
	]);
	expect(hasDial(opened, width)).toBe(true);
	expect(hasDial(opened, opacity)).toBe(false);
	expect(openDial(opened, width)).toBe(opened);
	expect(closeDial(opened, width).dials).toEqual([]);
	expect(closeDial(look, width)).toBe(look);
});

test('of one that follows the value at loud is opened, and both ends are closed', () => {
	const following = follow(look, width, 'bass', 0, 1);
	expect(openDial(following, width).dials[0]).toMatchObject({ end: 'to' });
	const faint = follow(look, opacity, 'bass', 0, 1);
	const mode = { key: waves.key, part: 'layer', name: 'mode' as 'opacity' } as const;
	expect(openDial(faint, mode).dials[0]).not.toHaveProperty('end');
	const ends = savedDial(savedDial(following, width, 'Least', 'from'), width, 'Most', 'to');
	expect(closeDial(ends, width).dials).toEqual([]);
});

test('a setting inside an effect is opened by its own name, and goes with that effect', () => {
	const smoke = { type: 'smoke2d', config: { blur: 2 } };
	const fade = { ...newMask('effect'), effect: { type: 'plasma2d' } };
	const layer = { ...newLayer('effect'), effect: smoke, mask: fade };
	const shows: Look = { name: 'Fog', layers: [layer], dials: [] };
	const at = (part: 'params' | 'mask', setting: string) => {
		return { key: layer.key, part, name: 'effect', setting } as const;
	};
	const blur = at('params', 'blur');
	const twist = at('mask', 'twist');
	const opened = openDial(openDial(shows, blur), twist);
	expect(opened.dials).toMatchObject([
		{ node: layer.key, param: 'effect', setting: 'blur' },
		{ node: fade.key, param: 'effect', setting: 'twist' }
	]);
	expect(opened.dials.map((dial) => placeOfDial(opened, dial))).toEqual([blur, twist]);
	expect(hasDial(opened, at('params', 'twist'))).toBe(false);

	// What a light has, also for one that the effect leaves at its default.
	const [first, second] = opened.dials;
	const turned = withDials(opened, { [first!.id]: 5, [second!.id]: 0.3 });
	expect(turned.layers[0]!.effect).toEqual({ type: 'smoke2d', config: { blur: 5 } });
	expect(turned.layers[0]!.mask!.effect).toEqual({ type: 'plasma2d', config: { twist: 0.3 } });

	const preset = { type: 'smoke2d', config: {} };
	expect(setEffect(opened, layer.key, 'params', preset).dials).toBe(opened.dials);
	const other = setEffect(opened, layer.key, 'params', { type: 'noise2d' });
	expect(other.dials).toEqual([second]);
	// Back as it was for that effect only: lights keep their values by its id.
	expect(openDial(other, blur, opened).dials).not.toContainEqual(first);
	const back = setEffect(other, layer.key, 'params', smoke);
	expect(openDial(back, blur, opened).dials).toContainEqual(first);
	expect(closeDial(opened, blur).dials).toEqual([second]);
});

test('one that is opened again is the one that was saved', () => {
	const saved = labelDial(openDial(look, width), width, 'Size');
	const closed = closeDial(saved, width);
	expect(openDial(closed, width, saved).dials).toEqual(saved.dials);
	// Of a follow, a light sets another thing.
	const following = openDial(follow(closed, width, 'bass', 0, 1), width, saved);
	expect(following.dials[0]!.id).not.toBe(saved.dials[0]!.id);
	// Nor of another mask.
	const size = { key: waves.key, part: 'mask', name: 'size' } as const;
	const masked = openDial(setMask(look, waves.key, newMask('shape')), size);
	const other = setMask(masked, waves.key, newMask('noise'));
	expect(openDial(other, size, masked).dials[0]!.id).not.toBe(masked.dials[0]!.id);
	const taken = { ...closed, dials: [{ ...saved.dials[0]!, node: night.key }] };
	expect(new Set(openDial(taken, width, saved).dials.map(({ id }) => id)).size).toBe(2);
});

test('a gradient takes the colors of an album when no other does', () => {
	const colors = { key: waves.key, part: 'params', name: 'gradient' } as const;
	const others = { ...colors, key: night.key };
	const both = openDial(openDial(look, colors), others);
	const main = chooseMainGradient(both, [colors, others]);
	expect(main.dials.map(({ id }) => id)).toEqual(['gradient', both.dials[1]!.id]);
	expect(chooseMainGradient(main, [others])).toBe(main);
	expect(chooseMainGradient(closeDial(main, colors), [others]).dials[0]!.id).toBe('gradient');
	// Lights may have a value for one that is saved, by its id.
	expect(chooseMainGradient(both, [colors, others], both)).toBe(both);
});

test('the gradient of a mask never takes the colors of an album', () => {
	const ofMask = { key: waves.key, part: 'mask', name: 'gradient' } as const;
	const colors = { key: night.key, part: 'params', name: 'gradient' } as const;
	const masked = openDial(setMask(look, waves.key, newMask('waves')), ofMask);
	expect(chooseMainGradient(masked, [ofMask])).toBe(masked);
	const both = openDial(masked, colors);
	const ids = chooseMainGradient(both, [ofMask, colors]).dials.map(({ id }) => id);
	expect(ids).toEqual([both.dials[0]!.id, 'gradient']);
});

test('a dial gets a name only when it has none', () => {
	const named = labelDial(openDial(look, width), width, 'Width of Waves');
	expect(labelOfDial(named, width)).toBe('Width of Waves');
	expect(labelDial(named, width, 'Other')).toBe(named);
	expect(labelOfDial(look, width)).toBeUndefined();
});
