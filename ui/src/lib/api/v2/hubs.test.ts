import { expect, test, vi } from 'vitest';
import { v2 } from '../http';
import { getHubs } from './hubs';

vi.mock('../http');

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
