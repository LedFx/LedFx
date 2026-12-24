import { expect, lightNamed, read, SHELF, test, choose } from './fixtures/ledfx';

test('duplicate a light, with the effect that it runs or without one', async ({
	page,
	request
}) => {
	const original = `/api/v2/virtuals/${SHELF}`;
	const before = await read(request, original);
	const data = { type: 'energy', config: { blur: 3 } };
	expect((await request.put(`${original}/effect`, { data })).ok()).toBe(true);
	const shelf = await read(request, original);

	await page.goto(`/#/light-settings/${SHELF}`);
	await choose(page, 'Shelf strip', 'Duplicate…');
	const dialog = page.getByRole('dialog', { name: /^Duplicate “/ });
	await expect(dialog).toContainText('It is off at first');
	const name = dialog.getByRole('textbox', { name: 'Name' });
	const save = dialog.getByRole('button', { name: 'Save' });
	await expect(name).toHaveValue('Shelf strip copy');
	await name.fill('desk');
	await expect(dialog).toContainText('This name is taken.');
	await expect(save).toBeDisabled();
	await name.fill('Stairs');
	await name.press('Enter');
	await expect(page.getByRole('heading', { name: 'Stairs', level: 1 })).toBeVisible();

	const copy = await lightNamed(request, 'Stairs');
	expect(copy.segments).toEqual(shelf.segments);
	expect(copy.config).toEqual({ ...shelf.config, name: 'Stairs' });
	expect(copy.effect).toEqual(shelf.effect);
	expect(copy.active).toBe(false);
	expect(await read(request, original)).toMatchObject({ active: true, effect: shelf.effect });

	// Without an effect, the copy stays off.
	await request.delete(`/api/v2/virtuals/${copy.id}/effect`);
	await page.getByRole('link', { name: 'Light settings' }).click();
	await page.getByRole('button', { name: 'More for “Stairs”' }).click();
	await page.getByRole('menuitem', { name: 'Duplicate…' }).click();
	await expect(dialog).not.toContainText('effect');
	await name.fill('Hall');
	await save.click();
	await expect(page.getByRole('heading', { name: 'Hall', level: 1 })).toBeVisible();
	const second = await lightNamed(request, 'Hall');
	expect(second).toMatchObject({ segments: shelf.segments, effect: null, active: false });

	for (const { id } of [copy, second]) await request.delete(`/api/v2/virtuals/${id}`);
	if (before.effect) {
		const { type, config } = before.effect;
		await request.put(`${original}/effect`, { data: { type, config } });
	} else await request.delete(`${original}/effect`);
	await request.patch(original, { data: { active: before.active } });
});
