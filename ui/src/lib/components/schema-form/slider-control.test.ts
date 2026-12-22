import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import SliderControl from './slider-control.svelte';

function show(value: number, limits = { min: 0.1, max: 64, step: 1 }) {
	const onchange = vi.fn();
	render(SliderControl, { label: 'Frequency', value, ...limits, disabled: false, onchange });
	return onchange;
}

test.each([0.32, 0.1, 5, 63.7, 9999, -3])('showing %d changes nothing', async (value) => {
	const onchange = show(value);
	await new Promise((done) => setTimeout(done, 50));
	expect(onchange).not.toHaveBeenCalled();
});

// The slider would correct each of these to the step below.
test.each([
	[0.125, 0.01],
	[0.0625, 0.001],
	[0.375, 0.01],
	[2.5, 1]
])('showing %d, halfway between two steps of %d, changes nothing', async (value, step) => {
	const onchange = show(value, { min: 0, max: 10, step });
	await new Promise((done) => setTimeout(done, 50));
	expect(onchange).not.toHaveBeenCalled();
});

test('each key press counts, also from between two steps', async () => {
	const user = userEvent.setup();
	const onchange = show(0.125, { min: 0, max: 1, step: 0.01 });
	screen.getByRole('slider').focus();
	await user.keyboard('{ArrowRight}');
	expect(onchange).toHaveBeenLastCalledWith(0.14);
	await user.keyboard('{ArrowLeft}');
	expect(onchange).toHaveBeenLastCalledWith(0.12);
});

test('a step up or down is a change, to a tidy number within the limits', async () => {
	const user = userEvent.setup();
	const onchange = show(5);
	screen.getByRole('slider').focus();
	await user.keyboard('{ArrowRight}');
	expect(onchange).toHaveBeenLastCalledWith(6);
	await user.keyboard('{Home}');
	expect(onchange).toHaveBeenLastCalledWith(0.1);
});
