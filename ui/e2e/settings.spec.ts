import { readFile } from 'node:fs/promises';
import { expect, SHELF, test, read } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

test('dim all lights at once, and switch them off', async ({ page, request }) => {
	const config = async () => (await request.get('/api/config')).json();
	const isOff = async () => (await read(request, '/api/v2/system')).lights_off;
	await page.goto('/#/');
	const all = page.getByRole('region', { name: m.shared_all_lights() });
	const brightness = all.locator('[data-field="global_brightness"]').getByRole('spinbutton');
	await expect(brightness).toHaveAttribute('aria-valuetext', m.shared_percent({ number: '100' }));
	await brightness.fill('40');
	await brightness.press('Enter');
	await expect.poll(async () => (await config()).global_brightness).toBe(0.4);
	await expect(brightness).toHaveValue('40');
	// Refused, and said as it was typed.
	await brightness.fill('140');
	await brightness.press('Enter');
	await expect(all.getByRole('alert')).toHaveText(
		m.limits_between({
			min: m.shared_percent({ number: '0' }),
			max: m.shared_percent({ number: '100' })
		})
	);
	await expect(brightness).toHaveValue('40');
	await all
		.getByRole('button', {
			name: m.field_row_reset({ label: ledfxTexts.schemas_global_brightness_title })
		})
		.click();
	await expect.poll(async () => (await config()).global_brightness).toBe(1);

	await all.getByRole('button', { name: m.lights_off_button() }).click();
	await expect.poll(isOff).toBe(true);
	const said = page.getByText(m.lights_off_now());
	// Someone else brings them back.
	await expect(all.getByRole('button', { name: m.lights_off_undo() })).toBeEnabled();
	await expect(said).toBeHidden(); // the button says it
	await request.patch('/api/v2/system', { data: { lights_off: false } });
	await expect(all.getByRole('button', { name: m.lights_off_button() })).toBeVisible();
	await expect(said).toBeHidden();

	// It says so on every page, with the way back.
	await all.getByRole('button', { name: m.lights_off_button() }).click();
	await page.getByRole('link', { name: m.page_scenes() }).click();
	const line = page.getByRole('main').getByText(m.lights_off_now());
	await expect(line).toBeVisible();
	await page.getByRole('main').getByRole('button', { name: m.lights_off_undo() }).click();
	await expect(line).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await expect.poll(isOff).toBe(false);
});

test('LedFx can leave the lights to another program', async ({ page, request }) => {
	const sends = async () => !(await read(request, '/api/v2/system')).sending_paused;
	await page.goto('/#/settings');
	const sending = page.getByRole('switch', { name: m.send_to_lights_title() });
	await sending.click();
	await expect.poll(sends).toBe(false);
	await page.getByRole('link', { name: m.page_lights(), exact: true }).click();
	await page.getByRole('main').getByRole('link', { name: m.page_settings() }).click();
	await expect(sending).not.toBeChecked();
	await sending.click();
	await expect.poll(sends).toBe(true);
});

test('change a setting that takes effect after a restart', async ({ page, request }) => {
	const connects = page.waitForEvent('websocket');
	await page.goto('/#/settings');
	const connection = await connects;
	const form = page.getByRole('form', { name: m.settings_form() });
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	const setting = form.locator('[data-field="global_transitions"]').getByRole('switch');
	await setting.click();
	const waits = page.getByText(m.settings_restart_needed());
	await expect(waits).toBeHidden();
	await form.getByRole('button', { name: m.action_save() }).click();
	await expect(waits).toBeVisible();
	await page.getByRole('button', { name: m.settings_restart_more() }).click();
	// Not with waitForEvent: WebKit says that the socket failed before it closes, and that would throw.
	const isGone = new Promise((done) => connection.once('close', done));
	await page
		.getByRole('dialog')
		.getByRole('button', { name: m.settings_restart_confirm() })
		.click();
	await isGone;
	// The page reads everything again once LedFx is back, which can be before it says that LedFx was away.
	await page.waitForResponse('**/api/v2/config');
	expect((await read(request, '/api/v2/system')).restart_required).toBe(false);
	await expect(waits).toBeHidden();
	await expect(setting).not.toBeChecked();
	expect((await read(request, '/api/v2/config')).global_transitions).toBe(false);
});

test('mappings of the previous UI can be saved, and stay in the browser', async ({ page }) => {
	const old = JSON.stringify({
		state: { midiMapping: { 0: { 11: { command: 'scene' } } }, config: { password: 'secret' } }
	});
	await page.goto('/#/settings');
	const row = page.getByRole('listitem').filter({ hasText: m.config_backup_mappings() });
	await expect(page.getByRole('button', { name: m.config_backup_export_button() })).toBeVisible();
	await expect(row).toBeHidden();

	await page.evaluate((value) => localStorage.setItem('ledfx-storage', value), old);
	await page.reload();
	const [download] = await Promise.all([
		page.waitForEvent('download'),
		row.getByRole('button', { name: m.action_save() }).click()
	]);
	expect(JSON.parse(await readFile(await download.path(), 'utf8'))).toEqual({
		midiMapping: { 0: { 11: { command: 'scene' } } }
	});
	expect(await page.evaluate(() => localStorage.getItem('ledfx-storage'))).toBe(old);
});

test('export everything, start over, and get it back from the file', async ({ page, request }) => {
	test.setTimeout(90_000);
	const broker = {
		name: 'Broker',
		topic: 'ledfx',
		ip_address: '127.0.0.1',
		port: 1,
		password: 'open sesame'
	};
	await request.post('/api/v2/integrations', { data: { type: 'mqtt', config: broker } });
	const server = { name: 'Kitchen', server_url: 'ws://127.0.0.1:1/my-key/sendspin' };
	await request.post('/api/v2/sendspin-servers', { data: server });
	const lights = async () => {
		const answer = await request.get('/api/v2/virtuals').catch(() => undefined);
		return answer?.ok() ? (await answer.json()).length : undefined;
	};
	const confirm = async (action: string) => {
		await page.getByRole('dialog').getByRole('button', { name: action, exact: true }).click();
		await expect(page.getByRole('dialog')).toBeHidden();
	};
	await page.goto('/#/settings');
	await page.getByRole('button', { name: m.config_backup_export_button() }).click();
	const [download] = await Promise.all([
		page.waitForEvent('download'),
		confirm(m.config_backup_export())
	]);
	expect(download.suggestedFilename()).toMatch(/^ledfx-config-\d{4}-\d\d-\d\d\.json$/);
	const file = await download.path();
	const text = await readFile(file, 'utf8');
	expect(JSON.parse(text).virtuals).toHaveLength(4);
	expect(text).not.toContain('open sesame');
	expect(text).not.toContain('my-key');

	await page.getByRole('button', { name: m.config_backup_reset_button() }).click();
	await confirm(m.config_backup_reset());
	await expect.poll(lights, { timeout: 20_000 }).toBe(0);
	await page.getByRole('link', { name: m.page_lights(), exact: true }).click();
	await expect(page.getByRole('region', { name: m.first_steps_title() })).toBeVisible({
		timeout: 20_000
	});

	await page.getByRole('link', { name: m.page_settings() }).click();
	const picker = page.getByLabel(m.config_backup_config_file());
	await picker.setInputFiles({
		name: 'holiday.json',
		mimeType: 'application/json',
		buffer: Buffer.from('not json')
	});
	// It says so, and asks nothing.
	await expect(page.getByText(m.config_backup_not_a_config())).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();

	// JSON of another program: LedFx refuses it, and goes on as it is.
	await picker.setInputFiles({
		name: 'package.json',
		mimeType: 'application/json',
		buffer: Buffer.from('{"name": "x", "version": "1.0.0"}')
	});
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: m.action_import(), exact: true }).click();
	await expect(dialog.getByRole('alert')).toBeVisible();
	await dialog.getByRole('button', { name: m.action_cancel() }).click();
	await expect(dialog).toBeHidden();

	await picker.setInputFiles(file);
	await confirm(m.action_import());
	await expect.poll(lights, { timeout: 20_000 }).toBe(4);
	// LedFx forgot the password and the key when it started over.
	const left = page.getByRole('status').filter({ hasText: m.imported_notes_secrets() });
	const line = (name: string, settings: string) => m.imported_notes_line({ name, settings });
	await expect(left).toContainText(line('Broker', 'password'), { timeout: 20_000 });
	await expect(left).toContainText(line('Kitchen', m.imported_notes_address()));
	await expect(left.getByRole('listitem')).toHaveCount(2);
	await left.getByRole('link', { name: 'Kitchen' }).click();
	await expect(page.getByRole('heading', { name: 'Kitchen', level: 1 })).toBeVisible();
	await page.goto(`/#/lights/${SHELF}`); // with the same ids
	await expect(page.getByRole('heading', { name: 'Shelf strip', level: 1 })).toBeVisible({
		timeout: 20_000
	});
	const [kitchen] = await read(request, '/api/v2/sendspin-servers');
	expect(await request.delete(`/api/v2/sendspin-servers/${kitchen.id}`)).toBeOK();
});
