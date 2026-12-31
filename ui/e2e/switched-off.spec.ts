import { expect, lights, ROOM, SHELF, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test('a light that goes off for another says so, with a way back', async ({ page, request }) => {
	const isOn = async (...ids: string[]) =>
		(await lights(request)).filter(({ id }) => ids.includes(id)).map(({ active }) => active);
	expect(await isOn(SHELF, ROOM)).toEqual([true, false]);

	await page.goto(`/#/lights/${ROOM}`);
	await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
	const said = page
		.getByRole('listitem')
		.filter({ has: page.getByRole('button', { name: m.switched_off_back() }) });
	await expect(said).toContainText('Shelf strip');
	await expect(said).toContainText('Whole room');
	expect(await isOn(SHELF, ROOM)).toEqual([false, true]);

	await page.goto('/#/');
	const shelf = page
		.getByRole('article')
		.filter({ has: page.getByRole('heading', { name: 'Shelf strip' }) });
	await expect(shelf).toContainText(m.light_card_taken_over({ name: 'Whole room' }));
	await said.getByRole('button', { name: m.switched_off_back() }).click();
	await expect(shelf).not.toContainText(m.light_card_taken_over({ name: 'Whole room' }));
	await expect.poll(() => isOn(SHELF, ROOM)).toEqual([true, false]);

	// The other way round: the switch of a light, and why the other is off, on its own page.
	const room = page
		.getByRole('article')
		.filter({ has: page.getByRole('heading', { name: 'Whole room' }) });
	await expect(room).toContainText(m.light_card_taken_over({ name: 'Shelf strip' }));
	await room.getByRole('link').click();
	await expect(page.getByText(m.light_page_switch_on({ name: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('switch', { name: 'Whole room' }).click();
	await expect(page.getByText(m.light_page_switch_on({ name: 'Shelf strip' }))).toBeHidden();
	await expect.poll(() => isOn(SHELF, ROOM)).toEqual([false, true]);

	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
	await request.delete(`/api/v2/virtuals/${ROOM}/effect`);
	expect(await isOn(SHELF, ROOM)).toEqual([true, false]);
});
