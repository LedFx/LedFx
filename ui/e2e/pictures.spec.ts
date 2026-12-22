import { expect, PANEL, test, read } from './fixtures/ledfx';

const pixel = Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64');

test('choose a picture for an effect, add your own, and remove it', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await (await request.get(effect)).json();
	await request.put(effect, { data: { type: 'imagespin' } });
	const source = async () => (await read(request, effect)).config.image_source;

	await page.goto(`/#/lights/${PANEL}`);
	const field = page.getByRole('button', { name: /^Picture/ });
	await expect(field).toContainText('The effect’s own');
	await field.click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const theirs = dialog.getByRole('region', { name: 'From LedFx' });
	await theirs.getByRole('button', { name: 'skull' }).click();
	await expect.poll(source).toBe('builtin://skull.gif');
	await expect(theirs.getByRole('button', { name: 'skull' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	const thumbnail = theirs.getByRole('button', { name: 'skull' }).locator('img');
	await expect
		.poll(() => thumbnail.evaluate((img: HTMLImageElement) => img.naturalWidth))
		.toBeGreaterThan(0);

	// One with a taken name replaces nothing until that is chosen.
	const file = { name: 'my_dot.gif', mimeType: 'image/gif', buffer: pixel };
	const mine = dialog.getByRole('region', { name: 'Yours' });
	await page.getByLabel('Picture file').setInputFiles(file);
	await expect.poll(source).toBe('my_dot.gif');
	const ask = page.getByRole('dialog', { name: 'Replace my dot?' });
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Cancel' }).click();
	await expect(ask).toBeHidden();
	await expect(mine.getByRole('button')).toHaveText(['my dot']);
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Replace', exact: true }).click();
	await expect(ask).toBeHidden();
	await expect(mine.getByRole('button')).toHaveText(['my dot']);
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Keep both' }).click();
	await expect.poll(source).toBe('my_dot (2).gif');
	await expect(mine.getByRole('button')).toHaveText(['my dot', 'my dot (2)']);

	await dialog.getByRole('button', { name: 'Remove “my dot (2)”' }).click();
	const confirm = page.getByRole('dialog', { name: 'Remove my dot (2)?' });
	await confirm.getByRole('button', { name: 'Remove' }).click();
	await expect(mine.getByRole('button')).toHaveText(['my dot']);
	await expect.poll(source).toBe('');

	const broken = { ...file, name: 'broken.gif', buffer: Buffer.from('no') };
	await page.getByLabel('Picture file').setInputFiles(broken);
	await expect(dialog.getByRole('alert')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(field).toContainText('The effect’s own');

	await request.delete('/api/v2/assets?path=my_dot.gif');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('a picture from the web stays until another is chosen, and none can be typed', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await (await request.get(effect)).json();
	const address = 'https://pictures.invalid/party_cat.gif';
	await request.put(effect, { data: { type: 'imagespin', config: { image_source: address } } });
	const source = async () => (await read(request, effect)).config.image_source;
	expect(await source()).toBe(address);

	await page.goto(`/#/lights/${PANEL}`);
	const field = page.getByRole('button', { name: /^Picture/ });
	await expect(field).toContainText('party cat');
	await expect(field).toContainText('From the web');
	await field.click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	await expect(dialog.getByRole('button', { name: 'skull' })).toBeVisible();
	await expect(dialog.getByRole('textbox')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	expect(await source()).toBe(address);

	await field.click();
	await dialog.getByRole('button', { name: 'skull' }).click();
	await expect.poll(source).toBe('builtin://skull.gif');
	await page.keyboard.press('Escape');
	await expect(field).not.toContainText('From the web');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});
