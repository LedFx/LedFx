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
	expect(screen.getAllByRole('status')[0]).toHaveTextContent('“Shelf” is trying this out');
	await user.click(screen.getByRole('button', { name: 'Put back “Rainbow”' }));
	expect(onputback).toHaveBeenCalled();
});

test('a light that runs the effect as it was saved can show that to compare', () => {
	show({ before: 'Bass wave', isSameEffect: true });
	expect(screen.getByRole('button', { name: 'Show the saved version' })).toBeVisible();
});

test('a light without an effect is turned off again', () => {
	show({});
	expect(screen.getByRole('button', { name: 'Switch “Shelf” off again' })).toBeVisible();
});

test('off its light it offers the way back', async () => {
	const { onshow, user } = show({ isOn: false, lost: 'effect', isDark: true });
	expect(screen.getAllByRole('status')[0]).toHaveTextContent(m.draft_bar_lost_effect(SHELF));
	expect(screen.getAllByRole('status')[1]).toHaveTextContent(/^$/);
	expect(screen.queryByRole('button', { name: /Switch “Shelf” off/ })).toBeNull();
	await user.click(screen.getByRole('button', { name: 'Put it on “Shelf” again' }));
	expect(onshow).toHaveBeenCalled();
});

test('before it was on its light, it offers that', () => {
	show({ isOn: false, wasShown: false, before: 'Rainbow' });
	expect(screen.getAllByRole('status')[0]).toHaveTextContent('Not tried out on “Shelf” yet.');
	expect(screen.getByRole('button', { name: 'Show it on “Shelf”' })).toBeVisible();
});

test('no way back to a light that is gone', async () => {
	const { onotherlight, user } = show({ isOn: false, lost: 'gone' });
	expect(screen.getAllByRole('button')).toHaveLength(1);
	await user.click(screen.getByRole('button', { name: 'Other light' }));
	expect(onotherlight).toHaveBeenCalled();
});

test('a refused, slowed and dark draft has a note for each', () => {
	show({ isStale: true, slowed: 'half_size', isDark: true });
	// The second one is for what comes below the buttons.
	const notes = [...screen.getAllByRole('status')[1]!.children].map((note) => note.textContent);
	expect(notes.map((note) => note!.trim())).toEqual([
		m.draft_bar_stale(SHELF),
		m.draft_bar_coarser(),
		m.draft_bar_dark(SHELF)
	]);
});

test('the test beat is switched on and off', async () => {
	const { ontestbeat, user } = show({ hearsTest: true });
	await user.click(screen.getByRole('button', { name: 'Test beat', pressed: true }));
	expect(ontestbeat).toHaveBeenCalledExactlyOnceWith(false);
});
