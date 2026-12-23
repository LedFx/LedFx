import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import FollowControl from './follow-control.svelte';
import type { Signal } from '$lib/builder/signals';

const source = (id: Signal['id'], name: string, kind: Signal['kind'], fallMs: number) => ({
	id,
	name,
	kind,
	help: '',
	riseMs: 0,
	fallMs
});
const signals: Signal[] = [
	source('bass', 'Bass', 'level', 200),
	source('kick', 'Kick', 'hit', 300)
];

function show(value: number | object) {
	const calls = { onfollow: vi.fn(), onstop: vi.fn(), onformula: vi.fn() };
	render(FollowControl, {
		label: 'Width',
		value: value as number,
		min: 0,
		max: 1,
		step: 0.01,
		signals,
		...calls
	});
	return { ...calls, user: userEvent.setup() };
}
const follow = { follow: 'bass', from: 0, to: 0.3, value: 0.3 };

test('choosing what to follow goes from the lowest to the value there was', async () => {
	const { onfollow, user } = show(0.3);
	await user.click(screen.getByRole('button', { name: 'Follow, for Width' }));
	expect(onfollow).not.toHaveBeenCalled();
	await user.click(screen.getByRole('radio', { name: 'Bass' }));
	// The value from before is the look's to keep.
	expect(onfollow).toHaveBeenLastCalledWith({ follow: 'bass', from: 0, to: 0.3 });
});

test('a follow is a sentence, and opens to change how quickly', async () => {
	const { onfollow, onstop, user } = show(follow);
	expect(screen.getByText('follows Bass, 0 to 0.3')).toBeVisible();
	await user.click(screen.getByRole('button', { name: 'Edit how Width follows' }));
	await user.click(screen.getByRole('radio', { name: 'Slow' }));
	expect(onfollow).toHaveBeenLastCalledWith({ ...follow, riseMs: 500, fallMs: 2000 });
	await user.click(screen.getByRole('button', { name: 'Stop following' }));
	expect(onstop).toHaveBeenCalled();
});

test('it opens at the signal that is chosen', async () => {
	const { user } = show({ ...follow, follow: 'kick' });
	await user.click(screen.getByRole('button', { name: 'Edit how Width follows' }));
	expect(screen.getByRole('radio', { name: 'Kick' })).toHaveFocus();
});

test('a formula is the last thing to choose', async () => {
	const { onformula, user } = show(0.3);
	await user.click(screen.getByRole('button', { name: 'Follow, for Width' }));
	await user.click(screen.getByRole('button', { name: 'Formula…' }));
	expect(onformula).toHaveBeenCalled();
});
