import { expect, test, vi } from 'vitest';
import type { Scene } from '../types';
import { bodyOf, linkOf, liveOf, type StoredOscMapping } from './osc';

vi.mock('../http');

const fader: StoredOscMapping = {
	id: 'ctl_a',
	control: { type: 'osc', message: '/1/fader1', sends_at_bottom: 0, sends_at_top: 127 },
	active: true,
	action: { type: 'brightness', virtual_id: 'vrt_x' }
};

test.each<StoredOscMapping['action']>([
	{ type: 'start_scene', scene_id: 'scn_x' },
	{ type: 'start_playlist', playlist_id: 'pls_x' },
	{ type: 'next_scene' },
	{ type: 'stop_playlist' },
	{ type: 'lights_off', when_pressed: 'follow' },
	{ type: 'press_pad', pad_set_id: 'ven_x', pad_index: 3, when_pressed: 'switch' },
	{ type: 'brightness', virtual_id: null },
	{
		type: 'effect_slider',
		virtual_id: 'vrt_x',
		setting: 'speed',
		effect_type: 'scan',
		from_share: 0.2,
		to_share: 1
	}
])('what a button or fader does goes back as it came: $type', (action) => {
	expect(bodyOf(linkOf({ ...fader, action })).action).toEqual(action);
});

test('only a fader has a range', () => {
	expect(bodyOf(linkOf(fader)).control).toEqual(fader.control);
	const scene = bodyOf({ ...linkOf(fader), does: 'scene', scene: 'scn_x' as Scene['id'] });
	expect(scene).toEqual({
		control: { type: 'osc', message: '/1/fader1' },
		active: true,
		action: { type: 'start_scene', scene_id: 'scn_x' }
	});
});

test('reads what comes in, and why a port does not listen', () => {
	const why = { reason: 'Another program has it', message: null };
	const live = liveOf({
		udp: { listens: true, why_not: null },
		tcp: { listens: false, why_not: why },
		messages: [
			{
				message: '/1/push1',
				value: null,
				times: 2,
				last_heard_at: '2027-01-01T10:00:00.500Z',
				outcome: 'failed',
				why,
				mappings: [
					{ control_mapping_id: 'ctl_a', outcome: 'switched_off', why: null },
					{ control_mapping_id: 'ctl_b', outcome: 'failed', why }
				]
			}
		],
		unreadable: 1,
		left_out: 2,
		tcp_without_frames: true
	});
	expect(live).toEqual({
		ports: { UDP: undefined, TCP: why.reason },
		messages: [
			{
				message: '/1/push1',
				value: null,
				times: 2,
				at: Date.parse('2027-01-01T10:00:00.500Z'),
				outcome: 'failed',
				why: why.reason,
				link: 'ctl_b'
			}
		],
		unreadable: 1,
		leftOut: 2,
		isTcpWithoutFrames: true
	});
});
