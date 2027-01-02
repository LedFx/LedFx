import { afterEach, expect, test, vi } from 'vitest';
import type { VirtualId } from './api/types';
import {
	byName,
	firstNames,
	freeName,
	isFound,
	keptOrder,
	numberAsSent,
	optionsByName,
	region,
	whyNot
} from './text';
import { m } from '$lib/paraglide/messages.js';

afterEach(() => vi.unstubAllGlobals());

test('says which light and why', () => {
	const missed = [
		{ virtual_id: 'vrt_a', reason: 'Cannot activate, no segments' },
		{ virtual_id: 'vrt_b', reason: 'It failed; the log has the details' }
	] as { virtual_id: VirtualId; reason: string }[];
	expect(whyNot(missed, (id) => (id === 'vrt_a' ? 'Shelf' : undefined))).toBe(
		`${m.shared_reason({ name: 'Shelf', reason: 'Cannot activate, no segments' })}. ${m.shared_reason({ name: m.shared_removed_light(), reason: 'It failed; the log has the details' })}.`
	);
});

test('a name that is taken gets the first free number', () => {
	expect(freeName('Bass wave', [])).toBe('Bass wave');
	const numbered = (number: number) => m.shared_numbered_name({ name: 'Bass wave', number });
	expect(freeName('Bass wave', ['bass wave ', numbered(2), 'Rain'])).toBe(numbered(3));
});

test('a search finds what has each of its words, in any order and place', () => {
	const texts = ['Scan', 'A short bar that runs to and fro.', 'knight rider'];
	for (const search of ['', ' scan ', 'BAR short', 'rider scan']) {
		expect(isFound(search, ...texts), search).toBe(true);
	}
	expect(isFound('short ring', ...texts)).toBe(false);
	expect(isFound('scana', ...texts)).toBe(false); // not across two texts
});

test('dates are written as where the browser is, in the language of the page', () => {
	const asked = (...languages: string[]) => vi.stubGlobal('navigator', { languages });
	asked('de-AT', 'en-AU', 'en');
	expect(region()).toBe('en-AU');
	asked('de-AT');
	expect(region()).toBe('en-GB');
});

test('names the first ones and counts the rest', () => {
	const [shelf, desk] = ['Shelf', 'Desk'].map((name) => m.shared_quoted({ name }));
	expect(firstNames(['Shelf'], 2)).toBe(shelf);
	expect(firstNames(['Shelf', 'Desk'], 2)).toBe(`${shelf} and ${desk}`);
	expect(firstNames(['Shelf', 'Desk', 'Bulb', 'Wall'], 2)).toBe(
		`${shelf}, ${desk} and ${m.shared_and_more({ count: 2 })}`
	);
});

test('a select offers the names in their order', () => {
	const lights = [
		{ id: 'vrt_a', name: 'Strip 10' },
		{ id: 'vrt_b', name: 'Strip 2' }
	];
	expect(optionsByName(lights)).toEqual([
		{ value: 'vrt_b', label: 'Strip 2' },
		{ value: 'vrt_a', label: 'Strip 10' }
	]);
});

test('a list goes by the numbers in its names', () => {
	const names = ['Strip 10', 'strip 2', 'Desk', 'Strip 1'].map((name) => ({ name }));
	expect(names.toSorted(byName).map(({ name }) => name)).toEqual([
		'Desk',
		'Strip 1',
		'strip 2',
		'Strip 10'
	]);
});

test('what comes later comes last, and what gets another name stays where it is', () => {
	const inOrder = keptOrder<{ id: string; name: string }>();
	const [desk, shelf, attic] = [
		{ id: 'dev_1', name: 'Desk' },
		{ id: 'dev_2', name: 'Shelf' },
		{ id: 'dev_3', name: 'Attic' }
	];
	const names = (...items: { id: string; name: string }[]) =>
		inOrder(items).map(({ name }) => name);
	expect(names(shelf, desk)).toEqual(['Desk', 'Shelf']);
	expect(names(attic, shelf, desk)).toEqual(['Desk', 'Shelf', 'Attic']);
	expect(names(attic, shelf, { ...desk, name: 'Table' })).toEqual(['Table', 'Shelf', 'Attic']);
	expect(names(attic, desk)).toEqual(['Desk', 'Attic']);
	expect(names(attic, shelf, desk)).toEqual(['Desk', 'Shelf', 'Attic']);
});

test('a number that came as a float is shown as somebody set it', () => {
	expect([0.6200000047683716, 1, 127, -0.10000000149011612].map(numberAsSent)).toEqual([
		'0.62',
		'1',
		'127',
		'-0.1'
	]);
	expect([1234567, 1000001].map(numberAsSent)).toEqual(['1234567', '1000001']);
});
