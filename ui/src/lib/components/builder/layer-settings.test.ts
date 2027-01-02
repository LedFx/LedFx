import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { newLayer, newMask, type Layer } from '$lib/builder/look';
import LayerSettings from './layer-settings.svelte';

const CUTOFF = 'Cut-off';
const cutoff = { type: 'number', title: CUTOFF, default: 1, minimum: 0.01, maximum: 1 };
const shape = { id: 'shape', name: 'Shape', schema: {} };
const waves = newLayer('waves');

function show(layer: Layer) {
	const onset = vi.fn();
	render(LayerSettings, {
		layer,
		type: { id: 'waves', name: 'Waves', schema: {} },
		mixing: { id: 'layer', name: 'Layer', schema: { properties: { mask_cutoff: cutoff } } },
		masks: [shape],
		signals: [],
		onheard: () => () => {},
		onset,
		onstop: vi.fn(),
		oneffect: vi.fn(),
		onmask: vi.fn(),
		oninvert: vi.fn()
	});
	return { onset, user: userEvent.setup() };
}

test('a layer without a mask has no cut-off', () => {
	show(waves);
	expect(screen.queryByText(CUTOFF)).toBeNull();
});

test('the cut-off of a mask belongs to the layer', async () => {
	const { onset, user } = show({ ...waves, mask: newMask('shape'), maskCutoff: 0.5 });
	const number = screen.getByRole('spinbutton', { name: CUTOFF });
	expect(number).toHaveValue(0.5);
	await user.clear(number);
	await user.type(number, '0.25');
	await user.tab();
	expect(onset).toHaveBeenLastCalledWith(
		'layer',
		expect.objectContaining({ key: 'mask_cutoff' }),
		0.25
	);
});
