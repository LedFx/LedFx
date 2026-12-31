import { expect, PANEL, read, SHELF, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

const pixel = Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64');

test('choose a picture for an effect, add your own, and remove it', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await (await request.get(effect)).json();
	await request.put(effect, { data: { type: 'imagespin' } });
	const source = async () => (await read(request, effect)).config.image_source;

	await page.goto(`/#/lights/${PANEL}`);
	const field = page.getByRole('button', { name: /^Picture/ });
	await expect(field).toContainText('The effect’s own picture');
	await field.click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const theirs = dialog.getByRole('region', { name: 'From LedFx' });
	await theirs.getByRole('button', { name: 'Flame' }).click();
	await expect.poll(source).toBe('builtin://flame.webp');
	await expect(theirs.getByRole('button', { name: 'Flame' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	const thumbnail = theirs.getByRole('button', { name: 'Flame' }).locator('img');
	await expect
		.poll(() => thumbnail.evaluate((img: HTMLImageElement) => img.naturalWidth))
		.toBeGreaterThan(0);

	// One with a taken name replaces nothing until that is chosen.
	const file = { name: 'my_dot.gif', mimeType: 'image/gif', buffer: pixel };
	const mine = dialog.getByRole('region', { name: 'Yours' });
	await page.getByLabel('Picture file').setInputFiles(file);
	await expect.poll(source).toBe('my_dot.gif');
	await expect(mine.getByRole('button', { name: 'my_dot.gif' })).toBeFocused();
	const ask = page.getByRole('dialog', { name: 'Replace “my_dot.gif”?' });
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
	const confirm = page.getByRole('dialog', { name: 'Remove “my_dot (2).gif”?' });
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
		m.picture_dialog_too_large({ name: 'huge.gif', megabytes: 10 })
	);
	expect(sent).toEqual([]);
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(field).toContainText('The effect’s own picture');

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
	await expect(dialog.getByRole('button', { name: 'Flame' })).toBeVisible();
	await expect(dialog.getByRole('textbox')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	expect(await source()).toBe(address);

	await field.click();
	await dialog.getByRole('button', { name: 'Flame' }).click();
	await expect.poll(source).toBe('builtin://flame.webp');
	await page.keyboard.press('Escape');
	await expect(field).not.toContainText('From the web');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('a picture that LedFx had before shows as the one in its place', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await read(request, effect);
	const config = { image_location: 'builtin://moonman.gif' };
	await request.put(effect, { data: { type: 'keybeat2d', config } });
	await page.goto(`/#/lights/${PANEL}`);
	const field = page.getByRole('button', { name: /^Picture/ });
	await expect(field).toContainText('Rising moon');
	await field.click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const moon = dialog.getByRole('button', { name: 'Rising moon' });
	await expect(moon).toHaveAttribute('aria-pressed', 'true');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('removing a picture says what uses it, and a light that did says that it is gone', async ({
	page,
	context,
	request
}) => {
	const effectOf = (light: string) => `/api/v2/virtuals/${light}/effect`;
	// Not one that shares LEDs with others: it would switch them off.
	const [panel, shelf] = [
		await read(request, effectOf(PANEL)),
		await read(request, effectOf(SHELF))
	];
	const name = '100% & #1.gif';
	const file = { name, mimeType: 'image/gif', buffer: pixel };
	const stored = await request.post('/api/v2/assets', { multipart: { path: name, file } });
	const { src } = await stored.json();
	const data = { type: 'imagespin', config: { image_source: src } };
	for (const light of [PANEL, SHELF]) {
		expect(await request.put(effectOf(light), { data })).toBeOK();
	}
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	const theirs = elsewhere.getByRole('button', { name: /^Picture/ });
	await expect(theirs.locator('img')).toBeVisible();
	await expect(theirs).toContainText(name);

	await page.goto(`/#/lights/${PANEL}`);
	await page.getByRole('button', { name: /^Picture/ }).click();
	await page.getByRole('button', { name: `Remove “${name}”` }).click();
	const question = page.getByRole('dialog', { name: `Remove “${name}”?` });
	const uses = question.getByRole('list', { name: 'What uses it' }).getByRole('listitem');
	await expect(uses).toHaveCount(2);
	await expect(uses.getByRole('link', { name: 'Shelf strip' })).toBeVisible();
	await question.getByRole('button', { name: 'Remove' }).click();
	await expect(question).toBeHidden();
	await expect(theirs).toContainText(m.picture_control_gone());

	const back = ({ type, config }: { type: string; config: object }) => ({ data: { type, config } });
	await request.put(effectOf(PANEL), back(panel));
	await request.put(effectOf(SHELF), back(shelf));
});

test('with many pictures, a search doesn’t hide what was added, nor stay unseen', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await read(request, effect);
	await request.put(effect, { data: { type: 'imagespin' } });
	let count = 25;
	let answerUse = () => {};
	const held = new Promise<void>((done) => (answerUse = done));
	await page.route('**/api/v2/assets', async (route) => {
		if (route.request().method() !== 'GET') return route.fallback();
		const answer = await route.fetch();
		const all: { name: string; src: string; source: string }[] = await answer.json();
		const mine = all.filter(({ source }) => source === 'user');
		const like = (index: number) => ({
			...all.find(({ source }) => source === 'builtin')!,
			name: `Star ${index}`,
			src: `builtin://star-${index}.gif`
		});
		const others = Array.from({ length: count - mine.length }, (_, index) => like(index));
		await route.fulfill({ response: answer, json: [...mine, ...others] });
	});
	// What uses the first of them is answered late, with nothing.
	await page.route('**/api/v2/assets/usage?*', async (route) => {
		const answer = await route.fetch();
		if (new URL(route.request().url()).searchParams.get('path') === 'sun.gif') {
			await held;
			return route.fulfill({ response: answer });
		}
		const presets = [{ effect_id: 'imagespin', preset_id: 'p', name: 'Moonlight' }];
		await route.fulfill({ response: answer, json: { ...(await answer.json()), presets } });
	});

	await page.goto(`/#/lights/${PANEL}`);
	await page.getByRole('button', { name: /^Picture/ }).click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const search = dialog.getByRole('searchbox');
	await search.fill('Star 17');
	await expect(dialog.getByRole('region').getByRole('button')).toHaveText(['Star 17']);
	const add = (name: string) =>
		page.getByLabel('Picture file').setInputFiles({ name, mimeType: 'image/gif', buffer: pixel });
	await add('moon.gif');
	await expect(dialog.getByRole('button', { name: 'moon.gif', exact: true })).toBeFocused();
	await expect(search).toHaveValue('');
	await add('sun.gif');
	await expect(dialog.getByRole('button', { name: 'sun.gif', exact: true })).toBeFocused();

	await dialog.getByRole('button', { name: 'Remove “sun.gif”' }).click();
	const about = (name: string) => page.getByRole('dialog', { name: `Remove “${name}”?` });
	await about('sun.gif').getByRole('button', { name: 'Cancel' }).click();
	await expect(about('sun.gif')).toBeHidden();
	await dialog.getByRole('button', { name: 'moon.gif', exact: true }).click();
	await dialog.getByRole('button', { name: 'Remove “moon.gif”' }).click();
	const uses = about('moon.gif').getByRole('list', { name: 'What uses it' });
	await expect(uses).toContainText('Moonlight');
	const late = page.waitForResponse((each) => each.url().includes('sun.gif'));
	answerUse();
	await (await late).finished();
	await expect(uses).toContainText('Moonlight');
	await about('moon.gif').getByRole('button', { name: 'Cancel' }).click();
	await expect(about('moon.gif')).toBeHidden();

	// Fewer than need a search: it stays while it hides some.
	await search.fill('moon');
	count = 20;
	await request.delete('/api/v2/assets?path=sun.gif');
	await expect(dialog.getByRole('region').getByRole('button')).toHaveText(['moon.gif']);
	await search.fill('');
	await expect(dialog.getByRole('button', { name: 'Star 7', exact: true })).toBeVisible();
	await expect(search).toBeHidden();
	await page.unrouteAll({ behavior: 'ignoreErrors' });
	await request.delete('/api/v2/assets?path=moon.gif');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});
