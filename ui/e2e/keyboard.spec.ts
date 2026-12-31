// Ways through the page with a keyboard alone.
import { expect, lightNamed, PANEL, read, SHELF, test } from './fixtures/ledfx';
import { addScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';

test('the text about a setting opens, and Tab goes on', async ({ page }) => {
	await page.goto(`/#/lights/${PANEL}`);
	const about = page.getByRole('button', { name: m.help_tip_about({ label: '' }) }).first();
	await about.focus();
	await expect(about).toHaveAccessibleDescription(/./);
	await page.keyboard.press('Enter');
	const text = page.locator('[data-slot=popover-content]');
	await expect(text).toBeVisible();
	await expect(about).toBeFocused();
	await page.keyboard.press('Escape');
	await expect(text).toBeHidden();
	await expect(about).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(text).toBeVisible();
	await page.keyboard.press('Tab');
	await expect(text).toBeHidden();
	await expect(about).not.toBeFocused();
	await expect(page.locator(':focus')).toBeVisible();
});

test('a button that goes grey for a while keeps the focus', async ({ page, request }) => {
	await page.goto('/#/');
	const off = page.getByRole('button', { name: m.lights_off_button() });
	await off.focus();
	let answer = () => {};
	let asked = 0;
	await page.route('**/api/v2/system', async (route) => {
		if (route.request().method() !== 'PATCH') return route.continue();
		asked++;
		await new Promise<void>((done) => (answer = done));
		await route.continue();
	});
	await page.keyboard.press('Enter');
	await expect(off).toBeDisabled();
	await page.keyboard.press('Enter'); // does nothing meanwhile
	answer();
	// The line on top has one too.
	const on = page.getByRole('button', { name: m.lights_off_undo() }).last();
	await expect(on).toBeEnabled();
	await expect(on).toBeFocused();
	expect(asked).toBe(1);
	await page.keyboard.press('Enter');
	await expect.poll(() => asked).toBe(2);
	answer();
	await expect(off).toBeFocused();
	expect((await read(request, '/api/v2/system')).lights_off).toBe(false);
});

test('a line that goes leaves the focus where somebody put it, or on the title', async ({
	page,
	request
}) => {
	await page.goto('/#/audio');
	const audio = page.getByRole('heading', { name: m.page_audio(), level: 1 });
	const scenes = page.getByRole('link', { name: m.page_scenes() });
	const on = page.getByRole('main').getByRole('button', { name: m.lights_off_undo() });
	for (const goesOn of [false, true]) {
		await request.patch('/api/v2/system', { data: { lights_off: true } });
		await page.reload(); // until then a message says it
		let answer = () => {};
		const answered = new Promise<void>((done) => (answer = done));
		await page.route('**/api/v2/system', async (route) => {
			if (route.request().method() === 'PATCH') await answered;
			await route.continue();
		});
		await on.focus();
		await page.keyboard.press('Enter');
		await expect(on).toBeDisabled();
		if (goesOn) await scenes.focus();
		answer();
		await expect(on).toBeHidden();
		await expect(goesOn ? scenes : audio).toBeFocused();
		await page.unroute('**/api/v2/system');
	}

	// Also when somebody switches them on elsewhere.
	for (const link of [undefined, scenes]) {
		await request.patch('/api/v2/system', { data: { lights_off: true } });
		await page.reload();
		await on.focus();
		await link?.focus();
		await request.patch('/api/v2/system', { data: { lights_off: false } });
		await expect(on).toBeHidden();
		await expect(link ?? audio).toBeFocused();
	}
});

test('a message that is closed or used gives the focus to the title', async ({ page, request }) => {
	const title = page.getByRole('heading', { name: m.page_scenes(), level: 1 });
	for (const name of [m.action_close(), m.lights_off_undo()]) {
		await page.goto('about:blank');
		await page.goto('/#/scenes');
		await expect(title).toBeVisible();
		await request.patch('/api/v2/system', { data: { lights_off: true } });
		const message = page.getByRole('listitem').filter({ hasText: m.lights_off_now() });
		await message.getByRole('button', { name }).focus();
		await page.keyboard.press('Enter');
		await expect(message).toBeHidden();
		await expect(title).toBeFocused();
		await request.patch('/api/v2/system', { data: { lights_off: false } });
	}
});

test('a field keeps the focus when somebody closes a message', async ({ page, request }) => {
	await page.goto('/#/add-device/e131');
	const field = page.getByRole('main').getByRole('textbox').first();
	await field.click();
	await request.patch('/api/v2/system', { data: { lights_off: true } });
	const message = page.getByRole('listitem').filter({ hasText: m.lights_off_now() });
	await message.getByRole('button', { name: m.action_close() }).click();
	await expect(message).toBeHidden();
	await expect(field).toBeFocused();
	await request.patch('/api/v2/system', { data: { lights_off: false } });
});

test('the keys lead to a message, and back when it is closed', async ({ page, request }) => {
	const title = page.getByRole('heading', { level: 1 });
	const field = page.getByRole('main').getByRole('textbox').first();
	const message = page.getByRole('listitem').filter({ hasText: m.lights_off_now() });
	for (const from of [field, undefined]) {
		await page.goto('about:blank');
		await page.goto('/#/add-device/e131');
		await expect(field).toBeVisible();
		await from?.click();
		await request.patch('/api/v2/system', { data: { lights_off: true } });
		await expect(message).toBeVisible();
		// To the messages, to this one, and to its first button.
		for (const key of ['Alt+T', 'Tab', 'Tab']) await page.keyboard.press(key);
		await expect(message.getByRole('button', { name: m.action_close() })).toBeFocused();
		await page.keyboard.press('Enter');
		await expect(message).toBeHidden();
		await expect.soft(from ?? title).toBeFocused();
		await request.patch('/api/v2/system', { data: { lights_off: false } });
	}
});

test('one press leads from an effect to its settings', async ({ page }) => {
	await page.goto(`/#/lights/${PANEL}`);
	const effects = page.getByRole('region', { name: m.shared_effects() });
	const current = effects.locator('[aria-pressed=true][aria-busy]');
	await current.focus();
	await page.keyboard.press('Tab');
	await expect(page.getByRole('button', { name: m.light_page_skip() }).last()).toBeFocused();
	await page.keyboard.press('Enter');
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await expect(settings).toBeFocused();
	await page.keyboard.press('Tab');
	await expect(settings.locator(':focus')).toBeVisible();
});

test('saving, discarding and removing leave the focus near', async ({ page, request }) => {
	await page.goto(`/#/light-settings/${SHELF}`);
	const form = page.getByRole('form', { name: m.shared_light_settings() });
	const name = form.locator('[data-field="name"]').getByRole('textbox');
	await name.fill('Upper shelf');
	await form.getByRole('button', { name: m.action_save() }).focus();
	await page.keyboard.press('Enter');
	await expect(page.getByText(m.shared_saved(), { exact: true })).toBeVisible();
	await expect(form.getByRole('button', { name: m.action_save() })).toBeFocused();
	await expect(form.getByRole('button', { name: m.action_save() })).toBeDisabled();
	await name.fill('Shelf');
	await form.getByRole('button', { name: m.save_form_discard() }).focus();
	await page.keyboard.press('Enter');
	await expect(form).toBeFocused();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { config: { name: 'Shelf strip' } } });

	const { id } = await lightNamed(request, 'Shelf strip');
	await addScene(request, 'Evening', id, 'rainbow');
	await page.goto('/#/scenes');
	await page.getByRole('button', { name: m.shared_more_for({ name: 'Evening' }) }).focus();
	await page.keyboard.press('Enter');
	await page.getByRole('menuitem', { name: m.action_remove_more() }).focus();
	await page.keyboard.press('Enter');
	// The scene goes from the list after the dialog is gone.
	await page.route('**/api/v2/scenes', async (route) => {
		await new Promise((done) => setTimeout(done, 1000));
		await route.continue();
	});
	const question = page.getByRole('dialog');
	await question.getByRole('button', { name: m.action_remove() }).focus();
	await page.keyboard.press('Enter');
	await expect(question).toBeHidden();
	await expect(page.getByRole('heading', { name: m.page_scenes(), level: 1 })).toBeFocused();
});
