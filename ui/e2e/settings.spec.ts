import { readFile } from 'node:fs/promises';
import { expect, SHELF, test, read } from './fixtures/ledfx';

test('dim and pause all lights at once', async ({ page, request }) => {
	const config = async () => (await request.get('/api/config')).json();
	const paused = async () => (await read(request, '/api/virtuals')).paused;
	await page.goto('/#/');
	const all = page.getByRole('region', { name: 'All lights' });
	const brightness = all.getByRole('spinbutton', { name: 'Brightness of all lights' });
	await brightness.fill('0.4');
	await brightness.press('Enter');
	await expect.poll(async () => (await config()).global_brightness).toBe(0.4);
	await all.getByRole('button', { name: 'Reset Brightness of all lights' }).click();
	await expect.poll(async () => (await config()).global_brightness).toBe(1);

	await all.getByRole('button', { name: 'Pause all' }).click();
	await expect.poll(paused).toBe(true);
	// Someone else lets them go on.
	await expect(all.getByRole('button', { name: 'Go on' })).toBeEnabled();
	await request.put('/api/virtuals');
	await expect(all.getByRole('button', { name: 'Pause all' })).toBeVisible();
	await all.getByRole('button', { name: 'Pause all' }).click();
	await all.getByRole('button', { name: 'Go on' }).click();
	await expect.poll(paused).toBe(false);
});

test('change a setting that counts after a restart', async ({ page, request }) => {
	await page.goto('/#/settings');
	const form = page.getByRole('form', { name: 'LedFx settings' });
	await form.getByRole('button', { name: 'Advanced' }).click();
	const setting = form.getByRole('switch', { name: 'One transition for all lights' });
	await setting.click();
	const waits = page.getByText('counts after a restart');
	await expect(waits).toBeHidden();
	await form.getByRole('button', { name: 'Save' }).click();
	await expect(waits).toBeVisible();
	await page.getByRole('button', { name: 'Restart…' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Restart' }).click();
	await expect(page.getByText('Connection to LedFx lost')).toBeVisible();
	await expect(page.getByText('Connection to LedFx lost')).toBeHidden({ timeout: 20_000 });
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

	await page.getByRole('button', { name: 'Start over…' }).click();
	await confirm('Start over');
	await expect.poll(lights, { timeout: 20_000 }).toBe(0);
	await page.getByRole('link', { name: 'Lights' }).click();
	await expect(page.getByRole('region', { name: 'First steps' })).toBeVisible({ timeout: 20_000 });

	await page.getByRole('link', { name: 'Settings' }).click();
	const picker = page.getByLabel('Config file');
	await picker.setInputFiles({
		name: 'holiday.json',
		mimeType: 'application/json',
		buffer: Buffer.from('not json')
	});
	await page.getByRole('dialog').getByRole('button', { name: 'Import' }).click();
	await expect(page.getByRole('dialog').getByRole('alert')).toHaveText(/not a LedFx config/);
	await page.getByRole('button', { name: 'Cancel' }).click();
	await expect(page.getByRole('dialog')).toBeHidden();

	await picker.setInputFiles(file);
	await confirm('Import');
	await expect.poll(lights, { timeout: 20_000 }).toBe(4);
	// LedFx forgot the password when it started over.
	const left = page.getByRole('status').filter({ hasText: 'Enter these again' });
	await expect(left).toContainText('Broker: password', { timeout: 20_000 });
	await page.goto(`/#/lights/${SHELF}`); // with the same ids
	await expect(page.getByRole('heading', { name: 'Shelf strip', level: 1 })).toBeVisible({
		timeout: 20_000
	});
});
