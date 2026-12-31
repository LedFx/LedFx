import { render, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { expect, test, vi } from 'vitest';
import schemas from '../../../../api/schemas.json';
import { parseFields } from '$lib/schema/fields';
import SchemaForm from './schema-form.svelte';

const fields = parseFields({
	properties: { speed: { type: 'number', minimum: 0, maximum: 1, title: 'Speed' } }
});

test('something else can stand around a setting, or in its place', () => {
	const wrap = createRawSnippet((field: () => { key: string }) => ({
		render: () => `<p>instead of ${field().key}</p>`
	}));
	render(SchemaForm, { fields, values: {}, onchange: () => {}, wrap: wrap as never });
	expect(screen.getByText('instead of speed')).toBeVisible();
	expect(screen.queryByRole('slider')).toBeNull();
});

test('the settings are in the order of the schema, whichever are required', () => {
	const text = (title: string) => ({ type: 'string', title });
	const properties = { icon: text('Icon'), address: text('Address'), path: text('Path') };
	const fields = parseFields({ properties, required: ['address'] });
	render(SchemaForm, { fields, values: {}, onchange: () => {} });
	const shown = screen.getAllByRole('textbox').map((box) => box.closest('[data-field]'));
	expect(shown.map((row) => row?.getAttribute('data-field'))).toEqual(['icon', 'address', 'path']);
});

test('a choice that takes other values too shows the one it has', () => {
	const words = { title: 'Method', 'x-ledfx-labels': { a: 'First' } };
	const method = { type: 'string', examples: ['a', 'b'], ...words };
	const fields = parseFields({ properties: { method } });
	const { rerender } = render(SchemaForm, { fields, values: { method: 'a' }, onchange: () => {} });
	expect(screen.getByRole('combobox', { name: 'Method' })).toHaveTextContent('First');
	rerender({ fields, values: { method: 'hfc' }, onchange: () => {} });
	expect(screen.getByRole('combobox', { name: 'Method' })).toHaveTextContent('hfc');
});

const SLIDERS = schemas
	.map(({ kind, type, schema }) => {
		const fields = parseFields(schema).filter((field) => field.kind === 'slider');
		return [`${kind} ${type}`, fields] as const;
	})
	.filter(([, fields]) => fields.length > 0);
test.each(SLIDERS)(
	'showing the sliders of %s between two steps changes none',
	async (_, fields) => {
		const onchange = vi.fn();
		const between = fields.map(
			(field) => [field.key, field.kind === 'slider' && field.min + field.step * 2.5] as const
		);
		render(SchemaForm, { fields, values: Object.fromEntries(between), onchange });
		await new Promise((done) => setTimeout(done, 20));
		expect(onchange).not.toHaveBeenCalled();
	}
);
