import { expect, test } from 'vitest';
import {
	add,
	follow,
	keyOfNode,
	move,
	newLayer,
	newMask,
	remove,
	setEffect,
	setMask,
	setParam,
	hasDial,
	withDials,
	type Look
} from './look';
import { errorsOf, fromDefinition, toDefinition, type Definition } from './wire';

/** The example of the engine's design: nothing of it was made here. */
const theirs = (): Definition => ({
	version: 1,
	nodes: [
		{ id: 'blue', type: 'solid', params: { color: '#000040' } },
		{
			id: 'wave',
			type: 'waves',
			name: 'Waves',
			params: {
				gradient: 'grd_0000000004',
				width: 0.3,
				brightness: { follow: 'bass', from: 0.2, to: 1 }
			}
		},
		{ id: 'edges', type: 'shape', params: { shape: 'circle', softness: 0.5 } },
		{ id: 'l1', type: 'layer', inputs: { image: 'blue' } },
		{
			id: 'l2',
			type: 'layer',
			inputs: { below: 'l1', image: 'wave', mask: 'edges' },
			params: { mode: 'normal', opacity: { formula: '0.5 + 0.5 * wave(t / 4)' } }
		}
	],
	output: 'l2',
	dials: [{ id: 'width', node: 'wave', param: 'width', label: 'Width' }]
});

const opened = (document: Definition) => fromDefinition(document, 'Theirs')!;
const ids = ({ nodes }: Definition) => nodes.map(({ id }) => id);

test('opens a document that somebody else wrote', () => {
	const look = opened(theirs());
	expect(look.name).toBe('Theirs');
	expect(look.layers.map(({ type }) => type)).toEqual(['waves', 'solid']);
	expect(look.layers[0]).toMatchObject({
		key: 'wave',
		node: 'l2',
		name: 'Waves',
		mode: 'normal',
		mask: { key: 'edges', type: 'shape' }
	});
	expect(look.layers[0]!.params.brightness).toEqual({ follow: 'bass', from: 0.2, to: 1 });
	expect(look.layers[1]).not.toHaveProperty('mode');
	expect(look.dials).toEqual([{ id: 'width', node: 'wave', param: 'width', label: 'Width' }]);
});

const unchanged: [string, () => Definition][] = [
	['the example', theirs],
	['another order', () => ({ ...theirs(), nodes: theirs().nodes.reverse() })],
	['nothing at all', () => ({ version: 1, nodes: [], output: null })],
	['no output and no dials', () => ({ version: 1, nodes: [] })],
	[
		'empty parts, given or left out',
		(): Definition => ({
			version: 1,
			nodes: [
				{ id: 'a', type: 'solid', params: {}, inputs: {} },
				{ id: 'b', type: 'layer', inputs: { image: 'a' }, params: {} }
			],
			output: 'b',
			dials: []
		})
	],
	[
		'nodes that nothing uses',
		() => {
			const document = theirs();
			document.nodes.splice(
				1,
				0,
				{ id: 'spare', type: 'noise' },
				{ id: 'other', type: 'layer', inputs: { image: 'spare', below: 'l1' } }
			);
			document.dials!.push({ id: 'd', node: 'spare', param: 'scale' });
			return document;
		}
	],
	[
		'times, values and a dial of one end',
		() => {
			const document = theirs();
			document.nodes[1]!.params!.brightness = {
				follow: 'kick',
				from: 1,
				to: 0,
				rise_ms: 0,
				value: 0.5
			};
			document.nodes[4]!.params = {
				opacity: { formula: 'bass', value: 0.7 },
				invert_mask: true,
				mask_cutoff: 0.4,
				hidden: false
			};
			document.dials = [{ id: 'w', node: 'wave', param: 'brightness', part: 'from' }];
			return document;
		}
	]
];

test.each(unchanged)('%s: saved unchanged, it is the same document', (_, make) => {
	expect(toDefinition(opened(make()))).toStrictEqual(make());
});

test('an edit keeps the order and the ids of what is there', () => {
	const look = opened({ ...theirs(), nodes: theirs().nodes.reverse() });
	const wider = toDefinition(setParam(look, { key: 'wave', part: 'params', name: 'width' }, 0.9));
	expect(ids(wider)).toEqual(['l2', 'l1', 'edges', 'wave', 'blue']);
	const moved = toDefinition(move(look, 'blue', -1));
	expect(ids(moved)).toEqual(ids(wider));
	expect(moved.output).toBe('l1');
	expect(moved.nodes[0]!.inputs).toEqual({ image: 'wave', mask: 'edges' });
	expect(moved.nodes[1]!.inputs).toEqual({ below: 'l2', image: 'blue' });
});

test('nodes that nothing uses outlive edits, without inputs that name nothing', () => {
	const document = theirs();
	document.nodes.push(
		{ id: 'own', type: 'solid' },
		{ id: 'other', type: 'layer', inputs: { image: 'own', below: 'l1' } },
		// These two can't be without the picture that goes.
		{ id: 'bare', type: 'layer', inputs: { image: 'blue' } },
		{ id: 'on it', type: 'layer', inputs: { image: 'own', below: 'bare' } }
	);
	document.dials = [{ id: 'dim', node: 'bare', param: 'opacity' }];
	const next = toDefinition(remove(opened(document), 'blue'));
	expect(ids(next)).toEqual(['wave', 'edges', 'l2', 'own', 'other', 'on it']);
	expect(next.nodes.at(-2)!.inputs).toEqual({ image: 'own' });
	expect(next.nodes.at(-1)!.inputs).toEqual({ image: 'own' });
	expect(next.dials ?? []).toEqual([]);
});

const sparks = newLayer('sparks', { amount: { formula: '0.2 + bass' }, colors: [1, 2] });
const waves = newLayer('waves', { width: 0.3, mirrored: true });
const night = newLayer('solid');
const fade = newMask('shape', { size: 1 });
const dial = { id: 'width_1', node: waves.key, param: 'width', label: 'Width' };
const made: Look = follow(
	setMask({ name: 'Made', layers: [sparks, waves, night], dials: [dial] }, waves.key, fade),
	{ key: waves.key, part: 'layer', name: 'opacity' },
	'kick',
	0,
	1
);

test('writes a look as the design does', () => {
	const document = toDefinition(made);
	expect(document.version).toBe(1);
	expect(document).not.toHaveProperty('name');
	expect(document.output).toBe(sparks.node);
	expect(ids(document)).toEqual([
		night.key,
		night.node,
		waves.key,
		fade.key,
		waves.node,
		sparks.key,
		sparks.node
	]);
	expect(document.nodes[1]).toStrictEqual({
		id: night.node,
		type: 'layer',
		inputs: { image: night.key }
	});
	expect(document.nodes[4]).toStrictEqual({
		id: waves.node,
		type: 'layer',
		inputs: { below: night.node, image: waves.key, mask: fade.key },
		params: { opacity: { follow: 'kick', from: 0, to: 1, value: 1 } }
	});
	const back = fromDefinition(document, 'Made')!;
	expect({ name: back.name, layers: back.layers, dials: back.dials }).toStrictEqual(made);
});

test('an empty look has no nodes and no output', () => {
	expect(toDefinition({ name: 'x', layers: [], dials: [] })).toStrictEqual({
		version: 1,
		nodes: [],
		output: null
	});
});

test('the nodes of a layer keep their ids from one version to the next', () => {
	const before = ids(toDefinition(made));
	expect(ids(toDefinition(add(made, newLayer('bars'))))).toEqual(expect.arrayContaining(before));
	expect(ids(toDefinition(move(made, night.key, -1))).sort()).toEqual([...before].sort());
});

test.each<[string, (document: Definition) => unknown]>([
	['an image used twice', (d) => (d.nodes[3]!.inputs!.image = 'wave')],
	['a mask that is also an image', (d) => (d.nodes[4]!.inputs!.mask = 'blue')],
	['inputs on a generator', (d) => (d.nodes[1]!.inputs = { in: 'blue' })],
	['a layer as an image', (d) => (d.nodes[4]!.inputs!.image = 'l1')],
	['an output that is no layer', (d) => (d.output = 'wave')],
	['a layer without an image', (d) => delete d.nodes[3]!.inputs!.image],
	['two nodes with one id', (d) => d.nodes.push({ ...d.nodes[0]! })],
	['an input that is not there', (d) => (d.nodes[4]!.inputs!.below = 'x')],
	['a loop', (d) => (d.nodes[3]!.inputs!.below = 'l2')],
	['a later version', (d) => Object.assign(d, { version: 2 })],
	['something we do not know', (d) => Object.assign(d.nodes[0]!, { speed: 1 })],
	['an unknown input of a layer', (d) => (d.nodes[4]!.inputs!.glow = 'blue')],
	['an unknown kind of setting', (d) => (d.nodes[0]!.params!.a = { curve: [] } as never)],
	['half a follow', (d) => (d.nodes[0]!.params!.a = { follow: 'bass' } as never)]
])('%s: no stack', (_, spoil) => {
	const document = theirs();
	spoil(document);
	expect(fromDefinition(document)).toBeUndefined();
});

test.each([undefined, null, 3, 'x', [], {}, { version: 1, nodes: [null] }])(
	'%j is no stack',
	(document) => expect(fromDefinition(document)).toBeUndefined()
);

test('says where LedFx refused', () => {
	const at = (...rest: (string | number)[]) => ({
		loc: ['body', 'definition', ...rest],
		msg: 'No'
	});
	const reasons = errorsOf(
		[
			at('nodes', 1, 'params', 'width'),
			at('nodes', 2, 'params', 'size'),
			at('nodes', 4, 'params', 'opacity', 'formula', 6),
			at('nodes', 4, 'params', 'invert_mask'),
			at('nodes', 4, 'params', 'mask_cutoff'),
			at('nodes', 1, 'params', 'brightness', 'rise_ms'),
			at('nodes', 4, 'inputs', 'below'),
			at('nodes', 0, 'type'),
			at('dials', 0, 'label')
		],
		theirs()
	);
	expect(reasons.map(({ place, dial }) => place ?? dial)).toEqual([
		{ key: 'wave', part: 'params', name: 'width' },
		{ key: 'wave', part: 'mask', name: 'size' },
		{ key: 'wave', part: 'layer', name: 'opacity', field: 'formula', position: 6 },
		{ key: 'wave', part: 'layer', name: 'invertMask' },
		{ key: 'wave', part: 'layer', name: 'mask_cutoff' },
		{ key: 'wave', part: 'params', name: 'brightness', field: 'riseMs' },
		{ key: 'wave', part: 'layer' },
		{ key: 'blue', part: 'params' },
		'width'
	]);
});

test('keeps a reason that belongs to nothing shown', () => {
	const document = theirs();
	document.nodes.push({ id: 'spare', type: 'noise' });
	const errors = [
		{ loc: ['body', 'definition'], msg: 'Too heavy' },
		{ loc: ['body', 'definition', 'nodes'], msg: 'Too many' },
		{ loc: ['body', 'definition', 'nodes', 99, 'params', 'a'], msg: 'Gone' },
		{ loc: ['body', 'definition', 'nodes', 5, 'params', 'a'], msg: 'Spare' }
	];
	expect(errorsOf(errors, document)).toEqual(errors.map(({ msg }) => ({ message: msg })));
});

/** Smoke, where Plasma is bright. */
const whole = (): Definition => ({
	version: 1,
	nodes: [
		{
			id: 'a',
			type: 'effect',
			params: {
				effect: { type: 'smoke2d', config: { gradient: '#ff0000', points: [1, { x: 2 }] } }
			}
		},
		{ id: 'b', type: 'effect', params: { effect: { type: 'plasma2d' } } },
		{ id: 'c', type: 'layer', inputs: { image: 'a', mask: 'b' } }
	],
	output: 'c'
});

test('an effect of LedFx in a layer and its mask stays as it was sent', () => {
	const look = opened(whole());
	expect(look.layers[0]!.effect?.type).toBe('smoke2d');
	expect(look.layers[0]!.mask?.effect).toEqual({ type: 'plasma2d' });
	expect(toDefinition(look)).toEqual(whole());
	for (const params of [{ effect: null }, {}]) {
		const none = whole();
		none.nodes[0]!.params = params as never;
		expect(toDefinition(opened(none))).toEqual(none);
	}
	const open = { ...whole(), dials: [{ id: 'd', node: 'a', param: 'effect', setting: 'blur' }] };
	expect(toDefinition(opened(open))).toEqual(open);
	const odd = whole();
	odd.nodes[0]!.params = { effect: { type: 7 } } as never;
	expect(fromDefinition(odd)).toBeUndefined();
});

test('another effect goes to the layer or to its mask', () => {
	const look = opened(whole());
	const noise = { type: 'noise2d', config: {} };
	const nodes = (next: Look) => toDefinition(next).nodes.map(({ params }) => params?.effect);
	expect(nodes(setEffect(look, 'a', 'params', noise))).toEqual([
		noise,
		{ type: 'plasma2d' },
		undefined
	]);
	expect(nodes(setEffect(look, 'a', 'mask', noise))[1]).toEqual(noise);
	expect(setEffect(look, 'a', 'mask', { type: 'plasma2d' })).toBe(look);
});

test('each node leads to its layer', () => {
	const look = opened(whole());
	expect(['a', 'b', 'c', 'x'].map((node) => keyOfNode(look, node))).toEqual([
		'a',
		'a',
		'a',
		undefined
	]);
});

test('a refused setting of an effect is found at its layer', () => {
	const at = ['body', 'definition', 'nodes'];
	const errors = [
		{ loc: [...at, 1, 'params', 'effect', 'config', 'blur'], msg: 'no' },
		{ loc: [...at, 0, 'params', 'effect', 'type'], msg: 'gone' }
	];
	expect(errorsOf(errors, whole())).toEqual([
		{ message: 'no', place: { key: 'a', part: 'mask', name: 'effect', setting: 'blur' } },
		{ message: 'gone', place: { key: 'a', part: 'params', name: 'effect' } }
	]);
});

test('null for what a dial leaves out is the same as leaving it out', () => {
	// As a program sends it that writes every field.
	const dial = { ...theirs().dials![0]!, setting: null, part: null };
	const document = { ...theirs(), dials: [dial] };
	const look = opened(document as never);
	expect(hasDial(look, { key: 'wave', part: 'params', name: 'width' })).toBe(true);
	const turned = withDials(look, { width: 0.7 });
	expect(turned.layers.find(({ key }) => key === 'wave')!.params.width).toBe(0.7);
	expect(toDefinition(look)).toEqual(document);
});
