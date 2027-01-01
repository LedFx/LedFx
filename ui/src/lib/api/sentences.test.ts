import { expect, test } from 'vitest';
import { inLanguage, type Sentences } from './sentences';

const GERMAN: Sentences = {
	light_not_active: '„{name}“ ist nicht an',
	greater_than: 'Nimm mehr als {gt}.',
	config_unreadable: 'Die Einstellungen sind nicht lesbar.',
	leds_missing: {
		value: 'count',
		forms: { one: '{count} LED fehlt', other: '{count} LEDs fehlen' }
	}
};
const said = <Data>(data: Data) => inLanguage(data, GERMAN, 'de');
const key = (key: string, params = {}) => ({ key, params });

test('each sentence is in the language of the page, wherever it is in the answer', () => {
	const trouble = {
		reason: '"Sofa" is not active',
		message: key('light_not_active', { name: 'Sofa' })
	};
	expect(said([{ name: 'Lamp', trouble }])).toMatchObject([
		{ name: 'Lamp', trouble: { reason: '„Sofa“ ist nicht an' } }
	]);
	const system = { config_error: 'Broken', config_error_message: key('config_unreadable') };
	expect(said(system).config_error).toBe('Die Einstellungen sind nicht lesbar.');
});

test('a message beside a reason, with no field of its own name, is the key of the reason', () => {
	const update = {
		cannot_install_reason: 'A newer LedFx is available, but it cannot be installed here.',
		cannot_install_reason_message: key('config_unreadable'),
		failure_reason: '"Sofa" is not active',
		failure_reason_message: key('light_not_active', { name: 'Sofa' })
	};
	expect(said(update)).toMatchObject({
		cannot_install_reason: 'Die Einstellungen sind nicht lesbar.',
		failure_reason: '„Sofa“ ist nicht an'
	});
});

test('when there is a field of its own name, a message is not the key of the reason', () => {
	const answer = {
		config_error: 'Broken',
		config_error_reason: 'Why it broke',
		config_error_message: key('config_unreadable')
	};
	expect(said(answer)).toMatchObject({
		config_error: 'Die Einstellungen sind nicht lesbar.',
		config_error_reason: 'Why it broke'
	});
});

test('a refused setting has its key as its type', () => {
	const errors = [
		{ loc: ['body', 'speed'], msg: 'Too low', type: 'greater_than', params: { gt: 0 } }
	];
	expect(said({ detail: 'No', errors }).errors[0]!.msg).toBe('Nimm mehr als 0.');
});

test('a number chooses the form', () => {
	const missing = (count: number) => ({ reason: 'x', message: key('leds_missing', { count }) });
	expect(said(missing(1)).reason).toBe('1 LED fehlt');
	expect(said(missing(3)).reason).toBe('3 LEDs fehlen');
});

test('what isn’t translated, has no key, or was typed by somebody stays as it is', () => {
	for (const data of [
		{ reason: 'New', message: key('newer_than_this_page') },
		{ reason: 'Plain', message: null },
		{ reason: 'Odd', message: key('constructor') },
		{ text: 'reason', message: 'Hello' }
	])
		expect(said(data)).toEqual(data);
});
