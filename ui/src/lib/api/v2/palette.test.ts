import { beforeEach, expect, test, vi } from 'vitest';
import { textOf, v2 } from '../http';
import { getPalette, getSwatchUse, updateSwatch } from './palette';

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

test('LedFx’s own colors show a translated name, and keep theirs', async () => {
	const color = (id: string, name: string, builtin: boolean) => ({
		id,
		name,
		value: '#f00',
		builtin
	});
	vi.mocked(v2.GET)
		.mockResolvedValueOnce([
			color('col_1', 'blue-aqua', true),
			color('col_2', 'blue', false)
		] as never)
		.mockResolvedValueOnce([] as never);
	vi.mocked(textOf).mockImplementationOnce(async (key) => `(${key})`);
	const { colors } = await getPalette();
	expect(colors.map(({ name, label }) => [name, label])).toEqual([
		['blue', 'blue'],
		['blue-aqua', '(color_name_blue_aqua)']
	]);
});

test('the saved effects that draw with it are among what uses it', async () => {
	vi.mocked(v2.GET).mockResolvedValue({
		virtual_ids: [],
		scene_ids: [],
		playlist_ids: [],
		presets: [],
		effect_ids: ['eff_1']
	} as never);
	expect((await getSwatchUse('gradients', 'grd_1')).effects).toEqual(['eff_1']);
});
