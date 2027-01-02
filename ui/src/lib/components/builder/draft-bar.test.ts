import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import DraftBar from './draft-bar.svelte';
import type { DraftState } from './types';
import { m } from '$lib/paraglide/messages.js';

const SHELF = { light: 'Shelf' };

function show(state: Partial<DraftState>) {
	const calls = { onotherlight: vi.fn(), onputback: vi.fn(), onshow: vi.fn(), ontestbeat: vi.fn() };
	const draft = {
		light: 'Shelf',
		isSameEffect: false,
		isOn: true,
		isOnScreen: false,
		wasShown: true,
		isStale: false,
		isDark: false,
		hearsTest: false,
		...state
	};
	render(DraftBar, { draft, ...calls });
	return { ...calls, user: userEvent.setup() };
}

test('says what pressing it does, by what the light does by itself', async () => {
	const { onputback, user } = show({ before: 'Rainbow' });
	expect(screen.getAllByRole('status')[0]).toHaveTextContent(m.draft_bar_on({ light: 'Shelf' }));
	await user.click(screen.getByRole('button', { name: m.draft_bar_put_back({ name: 'Rainbow' }) }));
	expect(onputback).toHaveBeenCalled();
});

test('a light that runs the effect as it was saved can show that to compare', () => {
	show({ before: 'Bass wave', isSameEffect: true });
	expect(screen.getByRole('button', { name: m.draft_bar_saved_version() })).toBeVisible();
});

test('a light without an effect is turned off again', () => {
	show({});
	expect(
		screen.getByRole('button', { name: m.draft_bar_turn_off({ light: 'Shelf' }) })
	).toBeVisible();
});

test('off its light it offers the way back', async () => {
	const { onshow, user } = show({ isOn: false, lost: 'effect', isDark: true });
	expect(screen.getAllByRole('status')[0]).toHaveTextContent(m.draft_bar_lost_effect(SHELF));
	expect(screen.getAllByRole('status')[1]).toHaveTextContent(/^$/);
	expect(
		screen.queryByRole('button', { name: m.draft_bar_turn_off({ light: 'Shelf' }) })
	).toBeNull();
	await user.click(screen.getByRole('button', { name: m.draft_bar_return({ light: 'Shelf' }) }));
	expect(onshow).toHaveBeenCalled();
});

test('before it was on its light, it offers that', () => {
	show({ isOn: false, wasShown: false, before: 'Rainbow' });
	expect(screen.getAllByRole('status')[0]).toHaveTextContent(
		m.draft_bar_not_shown({ light: 'Shelf' })
	);
	expect(screen.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf' }) })).toBeVisible();
});

test('no way back to a light that is gone', async () => {
	const { onotherlight, user } = show({ isOn: false, lost: 'gone' });
	expect(screen.getAllByRole('button')).toHaveLength(1);
	await user.click(screen.getByRole('button', { name: m.draft_bar_other() }));
	expect(onotherlight).toHaveBeenCalled();
});

test('there is one note at a time, and what matters most comes first', () => {
	// The second one is for what comes below the buttons.
	const note = () => screen.getAllByRole('status').at(-1);
	show({ isStale: true, slowed: 'half_size', isDark: true });
	expect(note()).toHaveTextContent(m.draft_bar_stale(SHELF));
	show({ slowed: 'half_size', isDark: true });
	expect(note()).toHaveTextContent(m.draft_bar_dark(SHELF));
	show({ isOn: false, slowed: 'half_size', isOnScreen: true });
	expect(note()).toHaveTextContent(m.draft_bar_coarser());
});

test('the slowest layer is named only while the draft is slowed down', () => {
	const slowest = m.draft_bar_less_often_for({ name: 'Smoke' });
	show({ slowest: 'Smoke' });
	expect(screen.queryByText(slowest)).toBeNull();
	show({ slowest: 'Smoke', slowed: 'half_rate' });
	expect(screen.getByText(slowest)).toBeVisible();
});

test('the test beat is switched on and off', async () => {
	const { ontestbeat, user } = show({ hearsTest: true });
	await user.click(screen.getByRole('button', { name: m.draft_bar_test_beat(), pressed: true }));
	expect(ontestbeat).toHaveBeenCalledExactlyOnceWith(false);
});
