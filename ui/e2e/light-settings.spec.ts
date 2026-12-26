import type { Request } from '@playwright/test';
import { expect, lightNamed, lights, read, ROOM, SHELF, test, choose } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';

test('make a light of two devices, trim it, show its parts, rename it, remove it', async ({
	page,
	request
}) => {
	await page.goto('/#/');
	await page.getByRole('button', { name: 'New light' }).click();
	const dialog = page.getByRole('dialog', { name: 'New light' });
	const make = dialog.getByRole('button', { name: 'Save' });
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Window');
	await expect(dialog.getByText('A light needs at least one device.')).toBeVisible();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('desk ');
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).check();
	await dialog.getByRole('checkbox', { name: 'Desk' }).check();
	await expect(dialog.getByText('This name is taken.')).toBeVisible();
	await expect(make).toBeDisabled();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Window');
	await make.click();

	await expect(page.getByRole('heading', { name: 'Window', level: 1 })).toBeVisible();
	await expect(page.getByText('168 LEDs on Shelf strip, Desk')).toBeVisible();
	await page.getByRole('button', { name: 'Rainbow', exact: true }).click();
	// It takes the pixels over.
	await expect.poll(async () => (await lightNamed(request, 'Window')).active).toBe(true);
	await expect.poll(async () => (await lightNamed(request, 'Shelf strip')).active).toBe(false);

	await page.getByRole('link', { name: 'Light settings' }).click();
	const pixels = page.getByRole('form', { name: 'LEDs' });
	const save = pixels.getByRole('button', { name: 'Save' });
	await expect(save).toBeDisabled();
	await pixels.getByRole('button', { name: 'Move “Part 1” down' }).click();
	await expect(pixels.getByRole('button', { name: 'Move “Part 2” up' })).toBeVisible();
	await pixels.getByRole('button', { name: 'Move “Part 2” up' }).click();
	await expect(pixels.getByRole('button', { name: 'Move “Part 1” down' })).toBeVisible();
	const first = pixels.getByRole('spinbutton', { name: 'Part 1: first LED' });
	await first.fill('11');
	await first.press('Tab');
	await expect(pixels.getByRole('slider', { name: 'Part 1: first LED' })).toHaveAttribute(
		'aria-valuenow',
		'11'
	);
	const last = pixels.getByRole('spinbutton', { name: 'Part 1: last LED' });
	await last.fill('500'); // the desk has 48
	await last.press('Tab');
	await expect(last).toHaveValue('48');
	await pixels.getByRole('listitem').first().getByRole('switch').click();
	await expect(pixels.getByRole('status')).toHaveText('158 LEDs');

	const isPattern = (each: Request, method: string) =>
		each.url().endsWith('/test-pattern') && each.method() === method;
	// The change isn't saved yet, and shows on the LEDs.
	const shown = page.waitForRequest(
		(each) => isPattern(each, 'PUT') && each.postDataJSON().parts[0].start === 10
	);
	await pixels.getByRole('switch', { name: 'Show the parts on the LEDs' }).click();
	expect((await (await shown).response())?.status()).toBe(200);

	await save.click();
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();
	await expect(save).toBeDisabled();
	const [desk, shelf] = (await lightNamed(request, 'Window')).segments;
	expect(desk).toMatchObject({ start: 10, end: 47, invert: true });
	expect(shelf).toMatchObject({ start: 0, end: 119, invert: false });

	const ends = page.waitForRequest((each) => isPattern(each, 'DELETE'));
	const settings = page.getByRole('form', { name: 'Light settings' });
	await settings.getByRole('textbox', { name: 'Name' }).fill('Big window');
	await settings.getByRole('button', { name: 'Save' }).click();
	await page.getByRole('link', { name: 'Big window' }).click();
	await ends;
	await expect(page.getByRole('heading', { name: 'Big window', level: 1 })).toBeVisible();

	await page.goBack();
	const scene = await addScene(
		request,
		'Evening',
		(await lightNamed(request, 'Big window')).id,
		'rainbow'
	);
	await choose(page, 'Big window', 'Remove…');
	await expect(page.getByRole('dialog').getByRole('listitem')).toHaveText([
		'The scene “Evening” changes.'
	]);
	await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await removeScene(request, scene);
	expect(await lights(request)).toHaveLength(4);
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
});

test('a number that was just typed is saved with one press', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	const pixels = page.getByRole('form', { name: 'LEDs' });
	const save = pixels.getByRole('button', { name: 'Save' });
	const end = async () =>
		(await read(request, `/api/v2/virtuals/${SHELF}`)).segments.at(-1).end + 1;
	const last = pixels.getByRole('spinbutton', { name: 'Part 1: last LED' });
	const before = await last.inputValue();
	expect(await end()).toBe(Number(before));
	await last.fill('60');
	await save.click();
	await expect.poll(end).toBe(60);
	await expect(save).toBeDisabled();

	// Typed again as it was: nothing to save.
	await last.fill('60');
	await last.press('Enter');
	await expect(save).toBeDisabled();
	await last.fill(before);
	await last.press('Enter');
	await expect.poll(end).toBe(Number(before));
});

test('a setting LedFx refuses says why, and nothing is saved', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${ROOM}`);
	const settings = page.getByRole('form', { name: 'Light settings' });
	const rotate = settings.getByRole('spinbutton', { name: 'Rotate' });
	await rotate.fill('1');
	await rotate.press('Tab');
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect(settings.locator('[data-field=rotate]').getByRole('alert')).toHaveText(
		/more than one row/
	);
	const { config } = await (await request.get(`/api/v2/virtuals/${ROOM}`)).json();
	expect(config.rotate).toBe(0);
	await settings.getByRole('button', { name: 'Discard' }).click();
	await expect(rotate).toHaveValue('0');
});

test('a light that somebody made can be removed on its own page', async ({ page, request }) => {
	const data = { config: { name: 'Corner' } };
	const { id } = await (await request.post('/api/v2/virtuals', { data })).json();
	await page.goto(`/#/lights/${id}`);
	await page.getByRole('button', { name: 'More for “Corner”' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	expect((await lights(request)).map(({ name }) => name)).not.toContain('Corner');
});

test("a device's own light goes with its device only", async ({ page }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	await expect(page.getByRole('form', { name: 'LEDs' })).toBeVisible();
	await page.getByRole('button', { name: 'More for “Shelf strip”' }).click();
	await expect(page.getByRole('menuitem', { name: 'Duplicate…' })).toBeVisible();
	await expect(page.getByRole('menuitem', { name: 'Remove…' })).toHaveCount(0);
});

test('nothing can be changed while it is saved, and the focus stays', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	const form = page.getByRole('form', { name: 'Light settings' });
	const name = form.getByRole('textbox', { name: 'Name' });
	let answer = () => {};
	await page.route(`**/api/v2/virtuals/${SHELF}`, async (route) => {
		if (route.request().method() !== 'PATCH') return route.continue();
		await new Promise<void>((done) => (answer = done));
		await route.continue();
	});
	await name.fill('Upper shelf');
	await name.press('Enter');
	await expect(form.getByRole('button', { name: 'Saving…' })).toBeVisible();
	await expect(form.locator('[inert]')).toHaveCount(1);
	answer();
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();
	await expect(name).toBeFocused();
	await expect(name).toHaveValue('Upper shelf');
	await page.unroute(`**/api/v2/virtuals/${SHELF}`);
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { config: { name: 'Shelf strip' } } });
});
