import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import FollowControl from './follow-control.svelte';
import type { OnHeard } from './types';
import type { Signal } from '$lib/builder/signals';
import { m } from '$lib/paraglide/messages.js';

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
	const stopped = vi.fn();
	const onheard = vi.fn<OnHeard>(() => stopped);
	render(FollowControl, {
		label: 'Width',
		value: value as number,
		min: 0,
		max: 1,
		step: 0.01,
		signals,
		onheard,
		...calls
	});
	return { ...calls, onheard, stopped, user: userEvent.setup() };
}
const follow = { follow: 'bass', from: 0, to: 0.3, value: 0.3 };

test('choosing what to follow goes from the lowest to the value there was', async () => {
	const { onfollow, user } = show(0.3);
	await user.click(
		screen.getByRole('button', { name: m.follow_control_button_label({ label: 'Width' }) })
	);
	expect(onfollow).not.toHaveBeenCalled();
	await user.click(screen.getByRole('radio', { name: 'Bass' }));
	// The value from before is the look's to keep.
	expect(onfollow).toHaveBeenLastCalledWith({ follow: 'bass', from: 0, to: 0.3 });
});

test('a follow is a sentence, and opens to change how quickly', async () => {
	const { onfollow, onstop, user } = show(follow);
	const sentence = m.stack_follows({ signal: 'Bass', from: '0', to: '0.3' });
	expect(screen.getByText(sentence)).toBeVisible();
	await user.click(
		screen.getByRole('button', { name: m.follow_control_edit_label({ label: 'Width' }) })
	);
	await user.click(screen.getByRole('radio', { name: m.follow_control_slow() }));
	expect(onfollow).toHaveBeenLastCalledWith({ ...follow, riseMs: 500, fallMs: 2000 });
	await user.click(screen.getByRole('button', { name: m.follow_control_stop() }));
	expect(onstop).toHaveBeenCalled();
});

test('it opens at the signal that is chosen', async () => {
	const { user } = show({ ...follow, follow: 'kick' });
	await user.click(
		screen.getByRole('button', { name: m.follow_control_edit_label({ label: 'Width' }) })
	);
	expect(screen.getByRole('radio', { name: 'Kick' })).toHaveFocus();
});

test('a formula is the last thing to choose', async () => {
	const { onformula, user } = show(0.3);
	await user.click(
		screen.getByRole('button', { name: m.follow_control_button_label({ label: 'Width' }) })
	);
	await user.click(screen.getByRole('button', { name: m.follow_control_formula() }));
	expect(onformula).toHaveBeenCalled();
});

test('while it is open, each signal shows how loud it is now', async () => {
	const { onheard, stopped, user } = show(follow);
	expect(onheard).not.toHaveBeenCalled();
	await user.click(
		screen.getByRole('button', { name: m.follow_control_edit_label({ label: 'Width' }) })
	);
	const flash = vi.fn();
	const meter = (name: string) =>
		screen.getByText(name, { selector: 'label' }).querySelector<HTMLElement>('[data-meter]')!;
	meter('Kick').animate = flash;
	const hear = onheard.mock.calls[0]![0];
	hear({ levels: { bass: 0.4 }, hits: new Set() });
	expect(meter('Bass').style.scale).toBe('0.4 1');
	expect(flash).not.toHaveBeenCalled();
	hear({ levels: { bass: 0.1 }, hits: new Set(['kick']) });
	expect(flash).toHaveBeenCalledOnce();

	await user.click(screen.getByRole('button', { name: m.action_done() }));
	expect(stopped).toHaveBeenCalled();
});
