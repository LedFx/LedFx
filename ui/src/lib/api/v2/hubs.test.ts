import { expect, test, vi } from 'vitest';
import { v2 } from '../http';
import { addHub, getHubs } from './hubs';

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

test('a name that was emptied is left out, so that LedFx picks one', async () => {
	vi.mocked(v2.POST).mockResolvedValue({ id: 'hub_1' } as never);
	await addHub('openrgb', { name: '', address: 'desk.local', port: 6742 });
	const body = { type: 'openrgb', name: undefined, address: 'desk.local', port: 6742 };
	expect(v2.POST).toHaveBeenCalledWith('/api/v2/hubs', { body });
});
