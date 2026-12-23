import { expect, test } from 'vitest';
import { linkOf, settingsOf, type DmxLink, type StoredMapping } from './dmx';

const wash = {
	id: 'map_a',
	type: 'fixture',
	name: null,
	active: true,
	universe: 2,
	channels: { dimmer: 5, r: 6, g: 7, b: 8 },
	virtual_id: 'vrt_x',
	pad_set_id: null,
	strobe_probability: 0.5
} as const satisfies StoredMapping;

test('a link has its channels in the order of a desk, and goes back as it came', () => {
	const link = linkOf(wash) as DmxLink;
	expect(link).toMatchObject({
		id: 'map_a',
		does: 'wash',
		channels: [5, 6, 7, 8],
		target: { kind: 'light', id: 'vrt_x' }
	});
	const { active, universe, channels, virtual_id, pad_set_id } = wash;
	expect(settingsOf(link)).toEqual({ active, universe, channels, virtual_id, pad_set_id });
});

test('one that becomes something else sends no light to a pad', () => {
	const target = { kind: 'venue', id: 'ven_y' } as never;
	const link = linkOf(wash) as DmxLink;
	expect(settingsOf({ ...link, does: 'press', channels: [9], target, pad: 3 })).toEqual({
		active: true,
		universe: 2,
		channels: { button: 9 },
		pad_set_id: 'ven_y',
		pad_index: 3
	});
});

test('a stored pad without a venue is sent as it is, for LedFx to say what is wrong', () => {
	const press = linkOf({
		id: 'map_b',
		type: 'trigger',
		name: null,
		active: true,
		universe: 0,
		channels: { button: 1 },
		pad_set_id: null,
		pad_index: 3,
		on_threshold: 200,
		off_threshold: 10
	}) as DmxLink;
	expect(press).toMatchObject({ target: undefined, pad: 3 });
	expect(settingsOf(press)).toMatchObject({ pad_set_id: null, pad_index: 3 });
});

test('one that LedFx cannot use says why', () => {
	const errors = [{ loc: ['type'], msg: 'Type must be trigger, color or fixture', type: 'x' }];
	expect(linkOf({ id: 'map_c', type: 'unusable', stored: { type: 'gone' }, errors })).toEqual({
		id: 'map_c',
		isBroken: true,
		reasons: ['Type must be trigger, color or fixture']
	});
});
