import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { newLayer } from '$lib/builder/look';
import LayerList from './layer-list.svelte';
import { m } from '$lib/paraglide/messages.js';

const types = [
	{ id: 'waves', name: 'Waves', schema: {} },
	{ id: 'solid', name: 'Color', schema: {} }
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
	const names = new Map([
		['a', 'Waves'],
		['b', 'Color']
	]);
	render(LayerList, { layers, names, types, ...calls });
	return { ...calls, user: userEvent.setup() };
}

test('the arrow keys on a handle move its layer', async () => {
	const { onmove, user } = show();
	screen.getByRole('button', { name: m.layer_list_move({ name: 'Waves' }) }).focus();
	await user.keyboard('{ArrowDown}');
	expect(onmove).toHaveBeenLastCalledWith('a', 1);
	onmove.mockClear();
	await user.keyboard('{ArrowUp}');
	expect(onmove).not.toHaveBeenCalled(); // it is on top already
	screen.getByRole('button', { name: m.layer_list_move({ name: 'Color' }) }).focus();
	await user.keyboard('{Home}');
	expect(onmove).toHaveBeenLastCalledWith('b', -1);
});

test('the eye says what it does', async () => {
	const { onhide, user } = show();
	await user.click(screen.getByRole('button', { name: m.layer_list_hide({ name: 'Waves' }) }));
	expect(onhide).toHaveBeenLastCalledWith('a', true);
	await user.click(screen.getByRole('button', { name: m.layer_list_show({ name: 'Color' }) }));
	expect(onhide).toHaveBeenLastCalledWith('b', false);
});

test('the menu removes a layer and says which', async () => {
	const { onremove, user } = show();
	screen.getByRole('button', { name: m.shared_more_for({ name: 'Waves' }) }).focus();
	await user.keyboard('{Enter}');
	// jsdom lays nothing out, so to the testing library the menu has no names.
	const item = async (text: string) =>
		(await screen.findByText(text)).closest<HTMLElement>('[role="menuitem"]')!;
	expect(await item(m.layer_list_up())).toHaveAttribute('data-disabled');
	(await item(m.action_remove())).focus();
	await user.keyboard('{Enter}');
	expect(onremove).toHaveBeenCalledWith('a', 'Waves');
});
