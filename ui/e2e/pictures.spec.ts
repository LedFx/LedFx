import { expect, PANEL, read, ROOM, test } from './fixtures/ledfx';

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
	await theirs.getByRole('button', { name: 'Burning skull' }).click();
	await expect.poll(source).toBe('builtin://skull.gif');
	await expect(theirs.getByRole('button', { name: 'Burning skull' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	const thumbnail = theirs.getByRole('button', { name: 'Burning skull' }).locator('img');
	await expect
		.poll(() => thumbnail.evaluate((img: HTMLImageElement) => img.naturalWidth))
		.toBeGreaterThan(0);

	// One with a taken name replaces nothing until that is chosen.
	const file = { name: 'my_dot.gif', mimeType: 'image/gif', buffer: pixel };
	const mine = dialog.getByRole('region', { name: 'Yours' });
	await page.getByLabel('Picture file').setInputFiles(file);
	await expect.poll(source).toBe('my_dot.gif');
	await expect(mine.getByRole('button', { name: 'my_dot.gif' })).toBeFocused();
	const ask = page.getByRole('dialog', { name: 'Replace my_dot.gif?' });
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Cancel' }).click();
	await expect(ask).toBeHidden();
	await expect(mine.getByRole('button')).toHaveText(['my_dot.gif']);
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Replace', exact: true }).click();
	await expect(ask).toBeHidden();
	await expect(mine.getByRole('button')).toHaveText(['my_dot.gif']);
	await page.getByLabel('Picture file').setInputFiles(file);
	await ask.getByRole('button', { name: 'Keep both' }).click();
	await expect.poll(source).toBe('my_dot (2).gif');
	await expect(mine.getByRole('button')).toHaveText(['my_dot (2).gif', 'my_dot.gif']);

	await dialog.getByRole('button', { name: 'Remove “my_dot (2).gif”' }).click();
	const confirm = page.getByRole('dialog', { name: 'Remove my_dot (2).gif?' });
	await confirm.getByRole('button', { name: 'Remove' }).click();
	await expect(mine.getByRole('button')).toHaveText(['my_dot.gif']);
	await expect.poll(source).toBe('');
	const add = dialog.getByRole('button', { name: 'Add your own…' });
	await expect(add).toBeFocused();

	const broken = { ...file, name: 'broken.gif', buffer: Buffer.from('no') };
	await page.getByLabel('Picture file').setInputFiles(broken);
	await expect(dialog.getByRole('alert')).toBeVisible();
	await expect(add).toBeFocused();
	// The page knows the limit, and sends nothing that is over it.
	const sent: string[] = [];
	page.on('request', (asked) => asked.method() === 'POST' && sent.push(asked.url()));
	const huge = { ...file, name: 'huge.gif', buffer: Buffer.alloc(11 * 1024 * 1024) };
	await page.getByLabel('Picture file').setInputFiles(huge);
	await expect(dialog.getByRole('alert')).toHaveText(
		'“huge.gif” is too large. A picture can have up to 10 MB.'
	);
	expect(sent).toEqual([]);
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
	const address = 'https://pictures.invalid/party%20cat.gif';
	await request.put(effect, { data: { type: 'imagespin', config: { image_source: address } } });
	const source = async () => (await read(request, effect)).config.image_source;
	expect(await source()).toBe(address);

	await page.goto(`/#/lights/${PANEL}`);
	const field = page.getByRole('button', { name: /^Picture/ });
	await expect(field).toContainText('party cat.gif');
	await expect(field).toContainText('From the web');
	await field.click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	await expect(dialog.getByRole('button', { name: 'Burning skull' })).toBeVisible();
	await expect(dialog.getByRole('textbox')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	expect(await source()).toBe(address);

	await field.click();
	await dialog.getByRole('button', { name: 'Burning skull' }).click();
	await expect.poll(source).toBe('builtin://skull.gif');
	await page.keyboard.press('Escape');
	await expect(field).not.toContainText('From the web');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('removing a picture says what uses it, and a light that did says that it is gone', async ({
	page,
	context,
	request
}) => {
	const effectOf = (light: string) => `/api/v2/virtuals/${light}/effect`;
	const before = await read(request, effectOf(PANEL));
	const name = '100% & #1.gif';
	const file = { name, mimeType: 'image/gif', buffer: pixel };
	const stored = await request.post('/api/v2/assets', { multipart: { path: name, file } });
	const { src } = await stored.json();
	const data = { type: 'imagespin', config: { image_source: src } };
	for (const light of [PANEL, ROOM]) {
		expect(await request.put(effectOf(light), { data })).toBeOK();
	}
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${ROOM}`);
	const theirs = elsewhere.getByRole('button', { name: /^Picture/ });
	await expect(theirs.locator('img')).toBeVisible();
	await expect(theirs).toContainText(name);

	await page.goto(`/#/lights/${PANEL}`);
	await page.getByRole('button', { name: /^Picture/ }).click();
	await page.getByRole('button', { name: `Remove “${name}”` }).click();
	const question = page.getByRole('dialog', { name: `Remove ${name}?` });
	const uses = question.getByRole('list', { name: 'What uses it' }).getByRole('listitem');
	await expect(uses).toHaveCount(2);
	await expect(uses.getByRole('link', { name: 'Whole room' })).toBeVisible();
	await question.getByRole('button', { name: 'Remove' }).click();
	await expect(question).toBeHidden();
	await expect(theirs).toContainText('LedFx doesn’t have it any more');

	await request.delete(effectOf(ROOM));
	await request.put(effectOf(PANEL), { data: { type: before.type, config: before.config } });
});
