import { expect, lightNamed, read, SHELF, test, choose } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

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
	await choose(page, 'Shelf strip', m.action_duplicate_more());
	const dialog = page.getByRole('dialog');
	const name = dialog.getByRole('textbox', { name: m.shared_name() });
	const save = dialog.getByRole('button', { name: m.action_save() });
	await expect(name).toHaveValue(m.duplicate_light_name({ name: 'Shelf strip' }));
	await name.fill('desk');
	await expect(dialog).toContainText(m.shared_name_taken());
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
	await page.getByRole('link', { name: m.shared_light_settings() }).click();
	await page.getByRole('button', { name: m.shared_more_for({ name: 'Stairs' }) }).click();
	await page.getByRole('menuitem', { name: m.action_duplicate_more() }).click();
	await expect(dialog).not.toContainText(m.duplicate_light_about_effect());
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
