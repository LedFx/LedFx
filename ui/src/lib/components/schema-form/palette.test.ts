import { expect, test } from 'vitest';
import type { Virtual } from '$lib/api/types';
import { backgroundOf, cssGradient, cssOf, lightsWith, swatchOf } from './palette';

const SAVED = [
	{ id: 'col_1', name: 'Dusk', label: 'Dusk', css: '#4B0082', builtin: false },
	{ id: 'col_2', name: 'indigo', label: 'Indigo', css: '#4b0082', builtin: true }
];

test('finds a saved colour by its id, or else by its look', () => {
	expect(swatchOf('col_2', SAVED)?.name).toBe('indigo');
	expect(swatchOf('#4b0082', SAVED)?.name).toBe('Dusk');
	expect(swatchOf('Dusk', SAVED)).toBeUndefined();
	expect(cssOf('col_1', SAVED)).toBe('#4B0082');
	expect(cssOf('#ffffff', SAVED)).toBe('#ffffff');
	expect(cssOf(null, SAVED)).toBe('');
});

test('takes the gradients LedFx makes', () => {
	const css = 'linear-gradient(90deg, rgb(255, 0, 0) 0%, #00f 100%)';
	expect(cssGradient(css)).toBe(css);
});

test.each([
	'',
	'red',
	'linear-gradient(url(http://x/y))',
	'linear-gradient(red, blue); color: red'
])('refuses "%s"', (text) => {
	expect(cssGradient(text)).toBeUndefined();
});

test('finds the lights whose effect holds a saved one', () => {
	const light = (name: string, config?: object) =>
		({ name, effect: config ? { type: 'any', config } : null }) as unknown as Virtual;
	const lights = [
		light('Desk', { color: 'col_1', speed: 2 }),
		light('Shelf', { gradient: 'grd_1', background: 'col_1' }),
		light('Panel', { color: '#4b0082' }),
		light('Room')
	];
	expect(lightsWith('col_1', lights).map(({ name }) => name)).toEqual(['Desk', 'Shelf']);
	expect(lightsWith('col_2', lights)).toEqual([]);
});

test('paints a colour as well as a gradient', () => {
	expect(backgroundOf('#4b0082')).toBe('linear-gradient(90deg, #4b0082 0% 100%)');
	const gradient = 'linear-gradient(90deg, rgb(255, 0, 0) 0%, #00f 100%)';
	expect(backgroundOf(gradient)).toBe(gradient);
	expect(backgroundOf('url(http://x/y)')).toBeUndefined();
});
