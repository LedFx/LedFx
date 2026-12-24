import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { newLayer } from '$lib/builder/look';
import LayerList from './layer-list.svelte';

const types = [
	{ id: 'waves', name: 'Waves', schema: {} },
	{ id: 'solid', name: 'Colour', schema: {} }
];
const layers = [
	{ ...newLayer('waves'), key: 'a' },
	{ ...newLayer('solid'), key: 'b', hidden: true }
];

function show() {
	const calls = {
		onselect: vi.fn(),
		onhide: vi.fn(),
		onmove: vi.fn(),
		onadd: vi.fn(),
		onduplicate: vi.fn(),
		onrename: vi.fn(),
		onremove: vi.fn()
	};
	render(LayerList, { layers, types, ...calls });
	return { ...calls, user: userEvent.setup() };
}

test('the arrow keys on a handle move its layer', async () => {
	const { onmove, user } = show();
	screen.getByRole('button', { name: 'Move “Waves”' }).focus();
	await user.keyboard('{ArrowDown}');
	expect(onmove).toHaveBeenLastCalledWith('a', 1);
	onmove.mockClear();
	await user.keyboard('{ArrowUp}');
	expect(onmove).not.toHaveBeenCalled(); // it is on top already
	screen.getByRole('button', { name: 'Move “Colour”' }).focus();
	await user.keyboard('{Home}');
	expect(onmove).toHaveBeenLastCalledWith('b', -1);
});

test('the eye says what it does', async () => {
	const { onhide, user } = show();
	await user.click(screen.getByRole('button', { name: 'Hide “Waves”' }));
	expect(onhide).toHaveBeenLastCalledWith('a', true);
	await user.click(screen.getByRole('button', { name: 'Show “Colour”' }));
	expect(onhide).toHaveBeenLastCalledWith('b', false);
});

test('the menu removes a layer and says which', async () => {
	const { onremove, user } = show();
	screen.getByRole('button', { name: 'More for “Waves”' }).focus();
	await user.keyboard('{Enter}');
	// jsdom lays nothing out, so to the testing library the menu has no names.
	const item = async (text: string) =>
		(await screen.findByText(text)).closest<HTMLElement>('[role="menuitem"]')!;
	expect(await item('Move up')).toHaveAttribute('data-disabled');
	(await item('Remove')).focus();
	await user.keyboard('{Enter}');
	expect(onremove).toHaveBeenCalledWith('a', 'Waves');
});
