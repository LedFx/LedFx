import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import NumberInput from './number-input.svelte';
import { m } from '$lib/paraglide/messages.js';

function show(value: number, more: { percentOf?: number; keeps?: boolean } = { percentOf: 1 }) {
	const onchange = vi.fn();
	render(NumberInput, {
		value,
		min: 0,
		max: 1,
		step: 0.01,
		'aria-label': 'Blur',
		onchange,
		...more
	});
	return { box: screen.getByRole('spinbutton'), onchange };
}
async function type(box: HTMLElement, text: string) {
	const user = userEvent.setup();
	await user.clear(box);
	await user.type(box, text);
	await user.tab();
}

test('a share is shown, read and typed as a percentage, and reported as LedFx has it', async () => {
	const { box, onchange } = show(0.29);
	expect(box).toHaveValue(29);
	expect(box).toHaveAttribute('aria-valuetext', m.shared_percent({ number: '29' }));
	expect(box).toHaveAttribute('max', '100');
	await type(box, '35');
	expect(onchange).toHaveBeenLastCalledWith(0.35);
	await type(box, '12.5');
	expect(onchange).toHaveBeenLastCalledWith(0.125);
});

test.each([
	[0.005, 0.5],
	[0.00001, 0.001],
	[0.0625, 6.25]
])('looking at %d between two steps changes nothing', async (value, shown) => {
	const { box, onchange } = show(value);
	expect(box).toHaveValue(shown);
	box.focus();
	box.blur();
	expect(onchange).not.toHaveBeenCalled();
});

test('a share keeps to its limits, and part of a percent is no rounding', async () => {
	const { box, onchange } = show(0.5, { percentOf: 1, keeps: true });
	await type(box, '140');
	expect(onchange).toHaveBeenLastCalledWith(1);
	await type(box, '33.3');
	expect(onchange).toHaveBeenLastCalledWith(0.333);
});

test('a number that is no share stays as it is', async () => {
	const { box, onchange } = show(0.3, {});
	expect(box).toHaveValue(0.3);
	expect(box).not.toHaveAttribute('aria-valuetext');
	await type(box, '0.4');
	expect(onchange).toHaveBeenLastCalledWith(0.4);
});
