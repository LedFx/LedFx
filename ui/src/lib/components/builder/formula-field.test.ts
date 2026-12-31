import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import FormulaField from './formula-field.svelte';
import type { FormulaProblem } from './types';
import { m } from '$lib/paraglide/messages.js';

afterEach(() => vi.useRealTimers());

function show(value = '', refused?: FormulaProblem) {
	const onchange = vi.fn();
	const names = [{ id: 'bass', name: 'Bass' }];
	const { unmount } = render(FormulaField, { label: 'Opacity', value, names, refused, onchange });
	const input = screen.getByRole<HTMLInputElement>('textbox', {
		name: m.formula_field_label({ label: 'Opacity' })
	});
	return { onchange, input, unmount, user: userEvent.setup() };
}

test('reports once, when typing pauses', async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const { onchange, input, user } = show();
	await user.type(input, '1+2');
	expect(onchange).not.toHaveBeenCalled();
	await vi.advanceTimersByTimeAsync(600);
	expect(onchange).toHaveBeenCalledExactlyOnceWith('1+2');
});

test('what was typed just before it goes is reported, once', async () => {
	const { onchange, user, input, unmount } = show();
	await user.type(input, '1+2');
	unmount();
	expect(onchange).toHaveBeenCalledExactlyOnceWith('1+2');
});

test('a signal goes in where the cursor is', async () => {
	const { input, user, onchange } = show('2 *  + 1');
	input.setSelectionRange(4, 4);
	await user.click(
		screen.getByRole('button', { name: m.formula_field_insert_name({ name: 'Bass' }) })
	);
	expect(input).toHaveValue('2 * bass + 1');
	expect(input).toHaveFocus();
	expect(input.selectionStart).toBe(8);
	await user.keyboard('{Enter}');
	expect(onchange).toHaveBeenLastCalledWith('2 * bass + 1');
});

test('a wrong one says where, until something else is typed', async () => {
	const { input, user } = show('1 + bas', { message: 'There is no "bas".', position: 4 });
	const reason = 'There is no "bas".';
	expect(screen.getByRole('alert')).toHaveTextContent(m.formula_field_at({ position: 5, reason }));
	expect(input).toHaveAttribute('aria-invalid', 'true');
	expect(screen.getByTestId('at')).toHaveTextContent('b');
	await user.type(input, 's');
	expect(screen.queryByRole('alert')).toBeNull();
});
