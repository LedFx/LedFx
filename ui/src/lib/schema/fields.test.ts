import { describe, expect, test } from 'vitest';
import schemas from '../../../api/schemas.json';
import { decimalsOf, parseFields, withNeeds, type Field } from './fields';

const parseOne = (property: object, rest: object = {}) =>
	parseFields({ properties: { it: property }, ...rest })[0]!;

describe('kinds', () => {
	test.each<[string, object, Partial<Field>]>([
		['a boolean', { type: 'boolean' }, { kind: 'toggle' }],
		[
			'a number with both limits',
			{ type: 'number', minimum: 0, maximum: 1 },
			{ kind: 'slider', min: 0, max: 1, step: 0.01 }
		],
		[
			'a small whole-number range',
			{ type: 'integer', minimum: 0, maximum: 3 },
			{ kind: 'slider', step: 1 }
		],
		[
			'a range too wide for a slider',
			{ type: 'integer', minimum: 20, maximum: 15000 },
			{ kind: 'number', min: 20, max: 15000, integer: true }
		],
		[
			'the channels of a universe, too many for a slider',
			{ type: 'integer', minimum: 1, maximum: 512 },
			{ kind: 'number', min: 1, max: 512, integer: true }
		],
		[
			'a number whose values are suggested',
			{ type: 'integer', minimum: 1, maximum: 100, examples: [10, 30, 60] },
			{ kind: 'choice', options: [10, 30, 60] }
		],
		[
			'a number with one example',
			{ type: 'integer', minimum: 1, maximum: 100, examples: [10] },
			{ kind: 'slider' }
		],
		['a number with one limit', { type: 'integer', minimum: 1 }, { kind: 'number', min: 1 }],
		['an enum', { type: 'string', enum: ['a', 'b'] }, { kind: 'choice', options: ['a', 'b'] }],
		[
			'an enum with labels',
			{ type: 'string', enum: ['a'], 'x-ledfx-labels': { a: 'First' } },
			{ kind: 'choice', labels: { a: 'First' } }
		],
		['a color', { type: 'string', format: 'color' }, { kind: 'color' }],
		['a gradient', { type: 'string', format: 'gradient' }, { kind: 'gradient' }],
		['a picture', { type: 'string', 'x-ledfx-picture': true }, { kind: 'picture' }],
		[
			'an enum whose options are explained',
			{ enum: ['auto', 'on'], 'x-ledfx-choice-help': { auto: 'For most.' } },
			{ kind: 'choice', optionHelp: { auto: 'For most.' } }
		],
		['a format it does not know', { type: 'string', format: 'ipv4' }, { kind: 'text' }],
		[
			'one example, which is no suggestion',
			{ type: 'string', examples: ['music.local'] },
			{ kind: 'text', suggestions: [], example: 'music.local' }
		],
		[
			'several examples, to choose from',
			{ type: 'string', examples: ['a', 'b'] },
			{ kind: 'text', suggestions: ['a', 'b'] }
		],
		[
			'several examples with labels, beside which other values work too',
			{ type: 'string', examples: ['a', 'b'], 'x-ledfx-labels': { a: 'First', b: 'Second' } },
			{ kind: 'choice', options: ['a', 'b'], labels: { a: 'First' }, takesOthers: true }
		],
		[
			'a reference',
			{ type: 'string', 'x-ledfx-enum-source': 'virtuals' },
			{ kind: 'reference', source: 'virtuals' }
		],
		[
			'a password, without a default to go back to',
			{ type: 'string', writeOnly: true, default: '' },
			{ kind: 'secret', default: undefined }
		],
		['a list of numbers', { type: 'array', items: { type: 'integer' } }, { kind: 'numbers' }],
		[
			'several of a source, of some types only',
			{
				type: 'array',
				maxItems: 100,
				items: { 'x-ledfx-enum-source': 'devices', 'x-ledfx-enum-types': ['wled'] }
			},
			{ kind: 'references', source: 'devices', types: ['wled'], max: 100 }
		],
		['another list', { type: 'array', items: {} }, { kind: 'unsupported' }],
		['nothing it knows', {}, { kind: 'unsupported' }]
	])('%s', (_, property, expected) => {
		expect(parseOne(property)).toMatchObject(expected);
	});

	test('"or null" is the same kind, and may be empty', () => {
		const field = parseOne({
			anyOf: [{ type: 'integer' }, { type: 'null' }],
			'x-ledfx-enum-source': 'audio_devices'
		});
		expect(field).toMatchObject({ kind: 'reference', nullable: true, default: null });
	});

	test('follows a reference to an enum', () => {
		const field = parseOne(
			{ $ref: '#/$defs/Order', default: 'RGB' },
			{ $defs: { Order: { type: 'string', enum: ['RGB', 'GRB'] } } }
		);
		expect(field).toMatchObject({ kind: 'choice', options: ['RGB', 'GRB'], default: 'RGB' });
	});
});

test('reads what a field says about itself', () => {
	const [field] = parseFields(
		{
			properties: {
				it: {
					type: 'string',
					title: 'RGB order mode',
					description: 'Which comes first',
					readOnly: true,
					'x-ledfx-leads': true
				}
			},
			required: ['it']
		},
		{ advanced: ['it'], restart: ['it'] }
	);
	expect(field).toMatchObject({
		label: 'RGB order mode',
		help: 'Which comes first',
		required: true,
		readOnly: true,
		restart: true,
		leads: true,
		advanced: true
	});
});

test('reads what a setting may vary with', () => {
	expect(parseOne({ type: 'number', 'x-ledfx-varies': 'pixel' }).varies).toBe('pixel');
	expect(parseOne({ type: 'number', 'x-ledfx-varies': 'time' }).varies).toBe('time');
	expect(parseOne({ type: 'number', 'x-ledfx-varies': 'never' }).varies).toBeUndefined();
});

test('leaves out hidden keys', () => {
	expect(
		parseFields({ properties: { a: {}, b: {} } }, { hidden: ['a'] }).map((f) => f.key)
	).toEqual(['b']);
});

test('a choice between objects has the settings of each', () => {
	const [field] = parseFields({
		properties: {
			action: {
				oneOf: [{ $ref: '#/$defs/Scene' }, { $ref: '#/$defs/Dark' }],
				discriminator: {
					propertyName: 'type',
					mapping: { scene: '#/$defs/Scene', dark: '#/$defs/Dark' }
				},
				'x-ledfx-labels': { dark: 'Make them dark' }
			}
		},
		$defs: {
			Scene: {
				properties: { type: { const: 'scene' }, scene_id: { 'x-ledfx-enum-source': 'scenes' } },
				required: ['type', 'scene_id']
			},
			Dark: { properties: { type: { const: 'dark' } } }
		}
	});
	expect(field).toMatchObject({
		kind: 'variant',
		by: 'type',
		options: ['scene', 'dark'],
		labels: { dark: 'Make them dark' },
		parts: { scene: [{ key: 'scene_id', kind: 'reference', required: true }], dark: [] }
	});
});

test('decimals of a step', () => {
	expect([1, 0.1, 0.01, 0.001].map(decimalsOf)).toEqual([0, 1, 2, 3]);
});

test('a setting can be needed while another one has a value', () => {
	const fields = parseFields(
		{
			properties: {
				sent: { type: 'string', enum: ['to one', 'to all'], default: 'to one' },
				address: { type: 'string' }
			},
			if: { properties: { sent: { const: 'to one' } } },
			then: { required: ['address'] }
		},
		{ advanced: ['address'] }
	);
	const addressWith = (values: object) =>
		withNeeds(fields, values as Record<string, unknown>).find(({ key }) => key === 'address');
	expect(addressWith({ sent: 'to one' })).toMatchObject({ required: true, advanced: false });
	expect(addressWith({ sent: 'to all' })).toMatchObject({ required: false, advanced: true });
	// Without a value its default counts.
	expect(addressWith({})).toMatchObject({ required: true });
});

test('several rules, and one of several values', () => {
	const rule = (key: string, values: string[], needed: string) => ({
		if: { properties: { [key]: { enum: values } } },
		then: { required: [needed] }
	});
	const fields = parseFields({
		properties: { by: {}, how: {}, key: {}, port: {} },
		allOf: [rule('by', ['a', 'b'], 'key'), rule('how', ['c'], 'port')]
	});
	const needed = (values: Record<string, unknown>) =>
		withNeeds(fields, values)
			.filter(({ required }) => required)
			.map(({ key }) => key);
	expect(needed({ by: 'b' })).toEqual(['key']);
	expect(needed({ by: 'x', how: 'c' })).toEqual(['port']);
	expect(needed({})).toEqual([]);
});

describe("every schema in LedFx's snapshot", () => {
	const plugins = schemas
		.filter(({ kind }) => ['effect', 'device', 'integration'].includes(kind))
		.map(({ kind, type, schema }) => [`${kind} ${type}`, schema] as const);

	test.each(plugins)('%s has a control for every setting', (_, schema) => {
		const fields = parseFields(schema);
		expect(fields).toHaveLength(Object.keys(schema.properties).length);
		const without = fields.filter((field) => field.kind === 'unsupported').map(({ key }) => key);
		expect(without).toEqual([]);
	});

	test('a default always lies on its slider', () => {
		for (const [name, schema] of plugins) {
			for (const field of parseFields(schema)) {
				if (field.kind !== 'slider' || typeof field.default !== 'number') continue;
				expect(field.default, `${name}.${field.key}`).toBeGreaterThanOrEqual(field.min);
				expect(field.default, `${name}.${field.key}`).toBeLessThanOrEqual(field.max);
			}
		}
	});
});
