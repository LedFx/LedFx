import type { Request } from '@playwright/test';
import { expect, lightNamed, lights, read, ROOM, SHELF, test, choose } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, typeName } from './fixtures/names';

test('make a light of two devices, trim it, show its parts, rename it, remove it', async ({
	page,
	request
}) => {
	await page.goto('/#/');
	await page.getByRole('button', { name: m.shared_new_light() }).click();
	const dialog = page.getByRole('dialog', { name: m.shared_new_light() });
	const make = dialog.getByRole('button', { name: m.action_save() });
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Window');
	await expect(dialog.getByText(m.new_light_none())).toBeVisible();
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('desk ');
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).check();
	await dialog.getByRole('checkbox', { name: 'Desk' }).check();
	await expect(dialog.getByText(m.shared_name_taken())).toBeVisible();
	await expect(make).toBeDisabled();
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Window');
	await make.click();

	await expect(page.getByRole('heading', { name: 'Window', level: 1 })).toBeVisible();
	await expect(
		page.getByText(m.light_page_pixels_on({ count: 168, devices: 'Shelf strip, Desk' }))
	).toBeVisible();
	await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
	// It takes the pixels over.
	await expect.poll(async () => (await lightNamed(request, 'Window')).active).toBe(true);
	await expect.poll(async () => (await lightNamed(request, 'Shelf strip')).active).toBe(false);

	await page.getByRole('link', { name: m.shared_light_settings() }).click();
	const pixels = page.getByRole('form', { name: m.light_parts_label() });
	const save = pixels.getByRole('button', { name: m.action_save() });
	await expect(save).toBeDisabled();
	await pixels
		.getByRole('button', {
			name: m.light_part_row_down({ name: m.light_parts_part({ number: 1 }) })
		})
		.click();
	await expect(
		pixels.getByRole('button', {
			name: m.light_part_row_up({ name: m.light_parts_part({ number: 2 }) })
		})
	).toBeVisible();
	await pixels
		.getByRole('button', { name: m.light_part_row_up({ name: m.light_parts_part({ number: 2 }) }) })
		.click();
	await expect(
		pixels.getByRole('button', {
			name: m.light_part_row_down({ name: m.light_parts_part({ number: 1 }) })
		})
	).toBeVisible();
	const first = pixels.getByRole('spinbutton', {
		name: m.light_part_first({ name: m.light_parts_part({ number: 1 }) })
	});
	await first.fill('11');
	await first.press('Tab');
	await expect(
		pixels.getByRole('slider', {
			name: m.light_part_first({ name: m.light_parts_part({ number: 1 }) })
		})
	).toHaveAttribute('aria-valuenow', '11');
	const last = pixels.getByRole('spinbutton', {
		name: m.light_part_last({ name: m.light_parts_part({ number: 1 }) })
	});
	await last.fill('500'); // the desk has 48
	await last.press('Tab');
	await expect(last).toHaveValue('48');
	await pixels.getByRole('listitem').first().getByRole('switch').click();
	await expect(pixels.getByRole('status')).toHaveText(m.shared_pixels({ count: 158 }));

	const isPattern = (each: Request, method: string) =>
		each.url().endsWith('/test-pattern') && each.method() === method;
	// The change isn't saved yet, and shows on the LEDs.
	const shown = page.waitForRequest(
		(each) => isPattern(each, 'PUT') && each.postDataJSON().parts[0].start === 10
	);
	await pixels.getByRole('switch', { name: m.light_parts_point() }).click();
	expect((await (await shown).response())?.status()).toBe(200);

	await save.click();
	await expect(page.getByText(m.shared_saved(), { exact: true })).toBeVisible();
	await expect(save).toBeDisabled();
	const [desk, shelf] = (await lightNamed(request, 'Window')).segments;
	expect(desk).toMatchObject({ start: 10, end: 47, invert: true });
	expect(shelf).toMatchObject({ start: 0, end: 119, invert: false });

	const ends = page.waitForRequest((each) => isPattern(each, 'DELETE'));
	const settings = page.getByRole('form', { name: m.shared_light_settings() });
	await settings.locator('[data-field="name"]').getByRole('textbox').fill('Big window');
	await settings.getByRole('button', { name: m.action_save() }).click();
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
	await choose(page, 'Big window', m.action_remove_more());
	const changes = page.getByRole('dialog').getByRole('listitem');
	await expect(changes).toHaveCount(1);
	await expect(changes).toContainText('Evening');
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	await removeScene(request, scene);
	expect(await lights(request)).toHaveLength(4);
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
});

test('a number that was just typed is saved with one press', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	const pixels = page.getByRole('form', { name: m.light_parts_label() });
	const save = pixels.getByRole('button', { name: m.action_save() });
	const end = async () =>
		(await read(request, `/api/v2/virtuals/${SHELF}`)).segments.at(-1).end + 1;
	const last = pixels.getByRole('spinbutton', {
		name: m.light_part_last({ name: m.light_parts_part({ number: 1 }) })
	});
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
	const settings = page.getByRole('form', { name: m.shared_light_settings() });
	const rotate = settings.locator('[data-field="rotate"]').getByRole('spinbutton');
	await rotate.fill('1');
	await rotate.press('Tab');
	await settings.getByRole('button', { name: m.action_save() }).click();
	await expect(settings.locator('[data-field=rotate]').getByRole('alert')).toHaveText(
		ledfxTexts.rotate_without_rows
	);
	const { config } = await (await request.get(`/api/v2/virtuals/${ROOM}`)).json();
	expect(config.rotate).toBe(0);
	await settings.getByRole('button', { name: m.save_form_discard() }).click();
	await expect(rotate).toHaveValue('0');
});

test('a light that somebody made can be removed on its own page', async ({ page, request }) => {
	const data = { config: { name: 'Corner' } };
	const { id } = await (await request.post('/api/v2/virtuals', { data })).json();
	await page.goto(`/#/lights/${id}`);
	await page.getByRole('button', { name: m.shared_more_for({ name: 'Corner' }) }).click();
	await page.getByRole('menuitem', { name: m.action_remove_more() }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	expect((await lights(request)).map(({ name }) => name)).not.toContain('Corner');
});

test("a device's own light goes with its device only", async ({ page }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	await expect(page.getByRole('form', { name: m.light_parts_label() })).toBeVisible();
	await page.getByRole('button', { name: m.shared_more_for({ name: 'Shelf strip' }) }).click();
	await expect(page.getByRole('menuitem', { name: m.action_duplicate_more() })).toBeVisible();
	await expect(page.getByRole('menuitem', { name: m.action_remove_more() })).toHaveCount(0);
});

test('nothing can be changed while it is saved, and the focus stays', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	const form = page.getByRole('form', { name: m.shared_light_settings() });
	const name = form.locator('[data-field="name"]').getByRole('textbox');
	let answer = () => {};
	await page.route(`**/api/v2/virtuals/${SHELF}`, async (route) => {
		if (route.request().method() !== 'PATCH') return route.continue();
		await new Promise<void>((done) => (answer = done));
		await route.continue();
	});
	await name.fill('Upper shelf');
	await name.press('Enter');
	await expect(form.getByRole('button', { name: m.action_saving() })).toBeVisible();
	await expect(form.locator('[inert]')).toHaveCount(1);
	answer();
	await expect(page.getByText(m.shared_saved(), { exact: true })).toBeVisible();
	await expect(name).toBeFocused();
	await expect(name).toHaveValue('Upper shelf');
	await page.unroute(`**/api/v2/virtuals/${SHELF}`);
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { config: { name: 'Shelf strip' } } });
});
