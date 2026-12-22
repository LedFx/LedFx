import { expect, test } from 'vitest';
import { oldMappings } from './old-mappings';

const command = (command: string, payload?: unknown) => ({ mode: 'command', command, payload });
const PAD = {
	0: command('play/pause'),
	9: command('padscreen'),
	12: command('brightness-up'),
	13: command('brightness-down')
};
/** What the old UI stores for someone who never opened its MIDI or gamepad windows. */
const UNTOUCHED = {
	midiMapping: { 0: { 11: { buttonNumber: 11 }, 12: { buttonNumber: 12 } } },
	midiType: 'Launchpad',
	mapping: { 0: PAD, 1: PAD },
	analogBrightness: { 0: false, 1: false },
	config: { password: 'secret' }
};
const read = (state: unknown) => oldMappings(() => JSON.stringify({ state, version: 1 }));

test('nothing to save without the old UI, or when nobody mapped anything', () => {
	expect(oldMappings(() => null)).toBeUndefined();
	expect(oldMappings(() => 'not json')).toBeUndefined();
	expect(read(UNTOUCHED)).toBeUndefined();
});

test('saves the mappings, and nothing else of what is stored', () => {
	const midiMapping = {
		0: { 11: { buttonNumber: 11, command: 'scene', payload: { scene: 'x' } } }
	};
	const { config, ...mappings } = UNTOUCHED;
	expect(config).toBeDefined();
	expect(read({ ...UNTOUCHED, midiMapping })).toEqual({ ...mappings, midiMapping });
});

test.each([
	['a button more', { mapping: { 0: { ...PAD, 5: command('scene', { scene: 'x' }) } } }],
	['a button that does something else', { mapping: { 0: { ...PAD, 9: command('scene') } } }],
	['a button less', { mapping: { 0: { 0: PAD[0] } } }],
	['a stick for the brightness', { analogBrightness: { 0: true } }]
])('sees %s on a gamepad', (_, change) => {
	expect(read({ ...UNTOUCHED, ...change })).toBeDefined();
});
