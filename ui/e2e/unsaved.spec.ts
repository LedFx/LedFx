import type { Page } from '@playwright/test';
import { expect, read, test } from './fixtures/ledfx';

const question = (page: Page) => page.getByRole('dialog', { name: 'Leave without saving?' });

test('asks before a link, Back or a reload loses what is typed', async ({ page, request }) => {
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Shelf strip' }).first().click();
	const name = page
		.getByRole('form', { name: 'Device settings' })
		.getByRole('textbox', { name: 'Name' });
	await name.fill('Shelf');
	const address = page.url();
	const entries = await page.evaluate(() => history.length);

	await page.goBack();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	await expect(page).toHaveURL(address);
	await expect(name).toHaveValue('Shelf');
	expect(await page.evaluate(() => history.length)).toBe(entries);

	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	await expect(page).toHaveURL(address);
	await expect(name).toHaveValue('Shelf');

	// The browser's own question.
	const asked = page.waitForEvent('dialog');
	await page.evaluate(() => void setTimeout(() => location.reload()));
	const native = await asked;
	expect(native.type()).toBe('beforeunload');
	await native.dismiss();
	await expect(name).toHaveValue('Shelf');

	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await question(page).getByRole('button', { name: 'Leave' }).click();
	await expect(page.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	await page.goBack();
	await expect(name).toHaveValue('Shelf strip');
	await page.goBack();
	await expect(page).toHaveURL(/#\/devices$/);
	await expect(question(page)).toBeHidden();
	expect((await read(request, '/api/v2/devices'))[0].config.name).toBe('Shelf strip');
});

test('a new device counts once something is typed, and saving it asks nothing', async ({
	page,
	request
}) => {
	const before = await read(request, '/api/v2/devices');
	await page.goto('/#/add-device/dummy');
	const form = page.getByRole('form', { name: 'Device settings' });
	const name = form.getByRole('textbox', { name: 'Name' });
	await expect(name).toBeVisible();
	await page.getByRole('link', { name: 'Devices' }).first().click();
	await expect(page.getByRole('heading', { name: 'Devices', level: 1 })).toBeVisible();

	await page.goBack();
	await name.fill('Spare');
	await page.getByRole('link', { name: 'Devices' }).first().click();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	const pixels = form.getByRole('spinbutton', { name: 'Pixel Count' });
	await pixels.fill('10');
	await pixels.press('Tab');
	await form.getByRole('button', { name: 'Add' }).click();
	await expect(page.getByRole('heading', { name: 'Spare', level: 1 })).toBeVisible();
	await expect(question(page)).toBeHidden();

	const added = (await read(request, '/api/v2/devices')).filter(
		({ id }: { id: string }) => !before.some((each: { id: string }) => each.id === id)
	);
	for (const { id } of added) await request.delete(`/api/v2/devices/${id}`);
});
