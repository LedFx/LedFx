import { expect, test } from 'vitest';
import { readAudio } from './audio';
import { m } from '$lib/paraglide/messages.js';

const input = (id: string, name: string, more = {}) => ({
	id,
	name,
	kind: 'system' as const,
	host_api: 'ALSA',
	available: true,
	...more
});

test('names what lists an input for people', () => {
	const { inputs, chosen, state, beatReason } = readAudio({
		items: [
			input('a', 'pulse'),
			input('b', 'kitchen', { kind: 'sendspin', host_api: null }),
			input('c', 'bar', { kind: 'snapcast', host_api: null }),
			input('d', 'phone', { kind: 'web', host_api: null })
		],
		chosen_id: 'b',
		active_id: null,
		state: 'idle',
		reason: null,
		message: null,
		beat_reason: 'too slow',
		beat_reason_message: null
	});
	expect(beatReason).toBe('too slow');
	expect(inputs.map(({ system }) => system)).toEqual([
		'ALSA',
		'Sendspin',
		'Snapcast',
		m.audio_system_browser()
	]);
	expect(chosen?.name).toBe('kitchen');
	expect(state).toBe('idle');
});
