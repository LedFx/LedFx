import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { HubId } from '../types';
import { getHubs, pairHub } from './hubs';

vi.mock('../http');

const job = (more: object) => ({
	id: 'job_1',
	kind: 'pair',
	status: 'running',
	can_cancel: true,
	progress: null,
	problem: null,
	result: null,
	...more
});
const waiting = job({ progress: { waiting_for: 'button', what_to_do: 'Press it.' } });
const paths = () => vi.mocked(v2.POST).mock.calls.map((call) => call[0] as string);

beforeEach(() => {
	vi.mocked(v2.GET).mockReset();
	vi.mocked(v2.POST).mockReset();
});

test('pairs with a new bridge by its address, and with a known one by its id', async () => {
	const done = job({ status: 'succeeded', result: { hub_id: 'hub_1' } });
	vi.mocked(v2.POST).mockResolvedValue(done as never);
	const { signal } = new AbortController();
	expect(await pairHub({ type: 'hue', address: '192.0.2.4' }, () => {}, signal)).toBe('hub_1');
	expect(await pairHub('hub_1' as HubId, () => {}, signal)).toBe('hub_1');
	expect(paths()).toEqual(['/api/v2/pairing', '/api/v2/hubs/{hub_id}/pairing']);
});

test('says what to press, and cancels the pairing when nobody waits for it any more', async () => {
	vi.mocked(v2.POST).mockResolvedValue(waiting as never);
	const page = new AbortController();
	const tell = vi.fn(() => page.abort());
	expect(await pairHub('hub_1' as HubId, tell, page.signal)).toBeUndefined();
	expect(tell).toHaveBeenCalledExactlyOnceWith('Press it.');
	expect(paths().at(-1)).toBe('/api/v2/jobs/{job_id}/cancel');
});

test('a hub that is neither online nor in trouble is still connecting', async () => {
	const hub = {
		id: 'hub_1',
		type: 'openrgb',
		name: 'Desk',
		address: '127.0.0.1',
		port: 6742,
		online: false,
		trouble: null,
		needs_pairing: false,
		device_ids: []
	};
	vi.mocked(v2.GET).mockResolvedValue([hub] as never);
	const [read] = await getHubs();
	expect(read).toMatchObject({ online: false, needsPairing: false });
	expect(read!.trouble).toBeUndefined();
});
