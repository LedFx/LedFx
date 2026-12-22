import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import { getSwatchUse, updateSwatch } from './palette';

vi.mock('../http');

const sent = () =>
	vi.mocked(v2.PATCH).mock.calls.map((call) => [call[0], (call[1] as { body: unknown }).body]);

beforeEach(() => {
	vi.mocked(v2.PATCH)
		.mockReset()
		.mockResolvedValue({ id: 'x', name: 'Dusk', value: '#000000', builtin: false } as never);
});

test('sends only the name, or only the look, of what changes', async () => {
	await updateSwatch('colors', 'col_1', { name: 'Dawn' });
	await updateSwatch('gradients', 'grd_1', { css: 'linear-gradient(90deg, red, blue)' });
	expect(sent()).toEqual([
		['/api/v2/colors/{color_id}', { name: 'Dawn' }],
		['/api/v2/gradients/{gradient_id}', { value: 'linear-gradient(90deg, red, blue)' }]
	]);
});

test('the saved effects that draw with it are among what uses it', async () => {
	vi.mocked(v2.GET).mockResolvedValue({
		virtual_ids: [],
		scene_ids: [],
		playlist_ids: [],
		presets: [],
		definition_ids: ['eff_1']
	} as never);
	expect((await getSwatchUse('gradients', 'grd_1')).effects).toEqual(['eff_1']);
});
