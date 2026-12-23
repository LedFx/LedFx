import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { HubId } from '../types';
import type { Offer } from './found';
import { pair, pairingOf } from './pairing';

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
	const bridge = { type: 'hue', address: '192.0.2.4' } as const;
	expect(await pair(bridge, () => {}, signal)).toEqual({ hub: 'hub_1' });
	expect(await pair('hub_1' as HubId, () => {}, signal)).toEqual({ hub: 'hub_1' });
	expect(paths()).toEqual(['/api/v2/pairing', '/api/v2/hubs/{hub_id}/pairing']);
});

test('says what to press, and cancels the pairing when nobody waits for it any more', async () => {
	vi.mocked(v2.POST).mockResolvedValue(waiting as never);
	const page = new AbortController();
	const tell = vi.fn(() => page.abort());
	expect(await pair('hub_1' as HubId, tell, page.signal)).toBeUndefined();
	expect(tell).toHaveBeenCalledExactlyOnceWith('Press it.');
	expect(paths().at(-1)).toBe('/api/v2/jobs/{job_id}/cancel');
});

test('a light that lets LedFx in is a device, with a light of its own', async () => {
	const done = job({ status: 'succeeded', result: { hub_id: null, device_id: 'dev_1' } });
	vi.mocked(v2.POST).mockResolvedValue(done as never);
	vi.mocked(v2.GET).mockResolvedValue({ id: 'dev_1', own_virtual_id: 'vrt_1' } as never);
	const offer = {
		type: 'nanoleaf',
		address: '192.0.2.9',
		config: { ip_address: '192.0.2.9', port: 16021, name: 'Canvas ADF9' }
	} as unknown as Offer;
	const { signal } = new AbortController();
	const paired = await pair(pairingOf(offer), () => {}, signal);
	expect(paired).toEqual({ device: 'dev_1', light: 'vrt_1' });
	expect(vi.mocked(v2.POST).mock.lastCall![1]).toMatchObject({
		body: { type: 'nanoleaf', address: '192.0.2.9', port: 16021, name: 'Canvas ADF9' }
	});
});

test('a bridge takes no more than its address', () => {
	const offer = { type: 'hue', address: '192.0.2.4', config: { address: '192.0.2.4', port: 443 } };
	expect(pairingOf(offer as unknown as Offer)).toEqual({ type: 'hue', address: '192.0.2.4' });
});
