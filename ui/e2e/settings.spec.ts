import { readFile } from 'node:fs/promises';
import { expect, SHELF, test, read } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test('dim all lights at once, and switch them off', async ({ page, request }) => {
	const config = async () => (await request.get('/api/config')).json();
	const isOff = async () => (await read(request, '/api/v2/system')).lights_off;
	await page.goto('/#/');
	const all = page.getByRole('region', { name: 'All lights' });
	const brightness = all.getByRole('spinbutton', { name: 'Brightness of all lights' });
	await expect(brightness).toHaveAttribute('aria-valuetext', '100%');
	await brightness.fill('40');
	await brightness.press('Enter');
	await expect.poll(async () => (await config()).global_brightness).toBe(0.4);
	await expect(brightness).toHaveValue('40');
	// Refused, and said as it was typed.
	await brightness.fill('140');
	await brightness.press('Enter');
	await expect(all.getByRole('alert')).toHaveText('Enter a number from 0% to 100%.');
	await expect(brightness).toHaveValue('40');
	await all.getByRole('button', { name: 'Reset Brightness of all lights' }).click();
	await expect.poll(async () => (await config()).global_brightness).toBe(1);

	await all.getByRole('button', { name: 'Lights off' }).click();
	await expect.poll(isOff).toBe(true);
	const said = page.getByText('Your lights are off.');
	// Someone else brings them back.
	await expect(all.getByRole('button', { name: 'Lights on' })).toBeEnabled();
	await expect(said).toBeHidden(); // the button says it
	await request.patch('/api/v2/system', { data: { lights_off: false } });
	await expect(all.getByRole('button', { name: 'Lights off' })).toBeVisible();
	await expect(said).toBeHidden();

	// It says so on every page, with the way back.
	await all.getByRole('button', { name: 'Lights off' }).click();
	await page.getByRole('link', { name: 'Scenes' }).click();
	const line = page.getByRole('main').getByText('Your lights are off.');
	await expect(line).toBeVisible();
	await page.getByRole('main').getByRole('button', { name: 'Lights on' }).click();
	await expect(line).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await expect.poll(isOff).toBe(false);
});

test('LedFx can leave the lights to another program', async ({ page, request }) => {
	const sends = async () => !(await read(request, '/api/v2/system')).sending_paused;
	await page.goto('/#/settings');
	const sending = page.getByRole('switch', { name: 'Send to the lights' });
	await sending.click();
	await expect.poll(sends).toBe(false);
	await page.getByRole('link', { name: 'Lights', exact: true }).click();
	await page.getByRole('main').getByRole('link', { name: 'Settings' }).click();
	await expect(sending).not.toBeChecked();
	await sending.click();
	await expect.poll(sends).toBe(true);
});

test('change a setting that takes effect after a restart', async ({ page, request }) => {
	const connects = page.waitForEvent('websocket');
	await page.goto('/#/settings');
	const connection = await connects;
	const form = page.getByRole('form', { name: 'LedFx settings' });
	await form.getByRole('button', { name: 'Advanced' }).click();
	const setting = form.getByRole('switch', { name: 'One transition for all lights' });
	await setting.click();
	const waits = page.getByText('takes effect after a restart');
	await expect(waits).toBeHidden();
	await form.getByRole('button', { name: 'Save' }).click();
	await expect(waits).toBeVisible();
	await page.getByRole('button', { name: 'Restart…' }).click();
	// Not with waitForEvent: WebKit says that the socket failed before it closes, and that would throw.
	const isGone = new Promise((done) => connection.once('close', done));
	await page.getByRole('dialog').getByRole('button', { name: 'Restart' }).click();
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
	const row = page.getByRole('listitem').filter({ hasText: 'MIDI and gamepad mappings' });
	await expect(page.getByRole('button', { name: 'Export…' })).toBeVisible();
	await expect(row).toBeHidden();

	await page.evaluate((value) => localStorage.setItem('ledfx-storage', value), old);
	await page.reload();
	const [download] = await Promise.all([
		page.waitForEvent('download'),
		row.getByRole('button', { name: 'Save' }).click()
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
	await page.getByRole('button', { name: 'Export…' }).click();
	const [download] = await Promise.all([page.waitForEvent('download'), confirm('Export')]);
	expect(download.suggestedFilename()).toMatch(/^ledfx-config-\d{4}-\d\d-\d\d\.json$/);
	const file = await download.path();
	const text = await readFile(file, 'utf8');
	expect(JSON.parse(text).virtuals).toHaveLength(4);
	expect(text).not.toContain('open sesame');
	expect(text).not.toContain('my-key');

	await page.getByRole('button', { name: 'Start over…' }).click();
	await confirm('Start over');
	await expect.poll(lights, { timeout: 20_000 }).toBe(0);
	await page.getByRole('link', { name: 'Lights', exact: true }).click();
	await expect(page.getByRole('region', { name: 'First steps' })).toBeVisible({ timeout: 20_000 });

	await page.getByRole('link', { name: 'Settings' }).click();
	const picker = page.getByLabel('Config file');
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
	await dialog.getByRole('button', { name: 'Import', exact: true }).click();
	await expect(dialog.getByRole('alert')).toBeVisible();
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(dialog).toBeHidden();

	await picker.setInputFiles(file);
	await confirm('Import');
	await expect.poll(lights, { timeout: 20_000 }).toBe(4);
	// LedFx forgot the password and the key when it started over.
	const left = page.getByRole('status').filter({ hasText: 'Enter these again' });
	await expect(left).toContainText('Broker: password', { timeout: 20_000 });
	await expect(left).toContainText('Kitchen: address');
	await left.getByRole('link', { name: 'Kitchen' }).click();
	await expect(page.getByRole('heading', { name: 'Kitchen', level: 1 })).toBeVisible();
	await page.goto(`/#/lights/${SHELF}`); // with the same ids
	await expect(page.getByRole('heading', { name: 'Shelf strip', level: 1 })).toBeVisible({
		timeout: 20_000
	});
	const [kitchen] = await read(request, '/api/v2/sendspin-servers');
	expect(await request.delete(`/api/v2/sendspin-servers/${kitchen.id}`)).toBeOK();
});
