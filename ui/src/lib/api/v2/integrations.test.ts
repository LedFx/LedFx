import { expect, test } from 'vitest';
import { readIntegration } from './integrations';

const mqtt = {
	id: 'itg_a',
	name: 'Broker',
	type: 'mqtt',
	active: true,
	status: 'connecting',
	trouble: { code: 'wrong_login', reason: 'It says no.', since: '2026-12-22T08:00:00Z' },
	config: { topic: 'ledfx' },
	secrets_set: ['password']
} as unknown as Parameters<typeof readIntegration>[0];

test('says what is wrong, and which secrets it has', () => {
	expect(readIntegration(mqtt)).toMatchObject({
		isLoaded: true,
		state: 'connecting',
		trouble: { reason: 'It says no.' },
		secrets: ['password']
	});
});

test('one that LedFx could not load can still be named', () => {
	const gone = { id: 'itg_b', name: 'Old one', type: 'gone', available: false } as const;
	expect(readIntegration(gone)).toMatchObject({ name: 'Old one', isLoaded: false, state: 'off' });
});
