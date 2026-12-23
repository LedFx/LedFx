import type { APIRequestContext } from '@playwright/test';
import { startWled, SYNC } from '../scripts/services.ts';
import type { components } from '../src/lib/api/generated/v2';
import { expect, read, test } from './fixtures/ledfx';
import { answerFound, foundEntry } from './fixtures/searches';

type Shown = components['schemas']['Integration_wled_audio_sync'];

const TYPE = 'wled_audio_sync';
const SHELF = { name: 'Kitchen shelf', ip_address: '127.0.0.11' };
const STAIRS = { name: 'Stairs', ip_address: '127.0.0.12' };
type Wled = Awaited<ReturnType<typeof startWled>>;
let shelf: Wled;
let stairs: Wled;

async function add(request: APIRequestContext, config: typeof SHELF): Promise<string> {
	const made = await request.post('/api/v2/devices', { data: { type: 'wled', config } });
	expect(made).toBeOK();
	return (await made.json()).id;
}
async function send(request: APIRequestContext, ids: string[]): Promise<string> {
	const data = { type: TYPE, config: { send_to: 'chosen', device_ids: ids }, active: true };
	const made = await request.post('/api/v2/integrations', { data });
	expect(made).toBeOK();
	return (await made.json()).id;
}
const settings = async (request: APIRequestContext) => {
	const all: Shown[] = await read(request, '/api/v2/integrations');
	return all.find(({ type }) => type === TYPE)!.config;
};

test.beforeAll(async () => {
	shelf = await startWled(SHELF.ip_address, SHELF.name);
	stairs = await startWled(STAIRS.ip_address, STAIRS.name);
});
test.afterAll(() => {
	shelf.stop();
	stairs.stop();
});
test.afterEach(async ({ request }) => {
	for (const { id } of await read(request, '/api/v2/integrations')) {
		await request.delete(`/api/v2/integrations/${id}`);
	}
	for (const { id, type } of await read(request, '/api/v2/devices')) {
		if (type === 'wled') await request.delete(`/api/v2/devices/${id}`);
	}
});

test('from a WLED’s page to sound for it, with no address to type', async ({ page, request }) => {
	const first = await add(request, SHELF);
	const second = await add(request, STAIRS);
	await page.goto(`/#/devices/${first}`);
	const section = page.getByRole('region', { name: 'Sound for WLED' });
	await section.getByRole('link', { name: 'Set this up' }).click();
	await expect(page.getByRole('region', { name: 'What you get' })).toBeVisible();
	const form = page.getByRole('form', { name: 'Integration settings' });
	await expect(form.getByText('Send to')).toBeHidden();
	await form.getByRole('button', { name: 'Connect', exact: true }).click();

	// Those that LedFx has are chosen, and each says how it is with it.
	await expect(page.getByRole('heading', { name: 'Sound for WLED', level: 1 })).toBeVisible();
	await expect(page.getByRole('checkbox', { name: 'Kitchen shelf' })).toBeChecked();
	const other = page.getByRole('checkbox', { name: 'Stairs' });
	await expect(other).toBeChecked();
	await other.click();
	const chosen = async () => (await settings(request)).device_ids;
	await expect.poll(chosen).toEqual([first]);
	await other.click();
	await expect.poll(chosen).toEqual([first, second]);

	// Its own page leads here, and removing it says what that means for the sound.
	await page.goto(`/#/devices/${second}`);
	const back = section.getByRole('link', { name: 'Sound for WLED' });
	await expect(back).toBeVisible();
	await page.getByRole('button', { name: 'Remove', exact: true }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText('“Sound for WLED” no longer sends to what is removed.');
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	await back.click();
	await page.getByRole('combobox', { name: 'Send to' }).click();
	await page.getByRole('option', { name: 'All WLEDs in the network' }).click();
	await expect(other).toBeHidden();
	await expect.poll(async () => (await settings(request)).send_to).toBe('all');
});

test('says what a WLED still needs, and sets it up when asked', async ({ page, request }) => {
	test.slow(); // it restarts
	const id = await send(request, [await add(request, SHELF), await add(request, STAIRS)]);
	await page.goto(`/#/integrations/${id}`);
	const row = page.getByRole('listitem').filter({ has: page.getByText('Kitchen shelf') });
	await expect(row).toContainText('not set to receive sound');
	await expect(row).toContainText('Sync mode: Receive');
	await expect(row).toContainText('The WLED then restarts');

	shelf.lock(true);
	const setUp = page.getByRole('button', { name: 'Set it up Kitchen shelf' });
	await setUp.click();
	await expect(row.getByRole('alert')).toContainText('PIN');
	expect(shelf.sync().mode).toBe(SYNC.OFF);

	shelf.lock(false);
	await setUp.focus();
	await page.keyboard.press('Enter');
	await expect(row).toContainText('Setting it up.');
	await expect(row).toContainText('It can take some minutes');
	await expect(setUp).toBeHidden();
	await expect(page.getByRole('heading', { name: 'Sound for WLED', level: 1 })).toBeFocused();
	// LedFx goes on with it, whoever looks.
	await page.reload();
	await expect(row).toContainText('Setting it up.');
	await expect(row).not.toContainText('Setting it up.', { timeout: 40_000 });
	await expect(row.getByRole('alert')).toBeHidden();
	await expect(setUp).toBeHidden();
	expect(shelf.sync()).toEqual({ port: 11_988, mode: SYNC.RECEIVE });
	expect(stairs.sync().mode).toBe(SYNC.OFF); // nobody asked for that one

	// One that comes back with something else changed is worth a look.
	stairs.startWithGamma(1);
	await page.getByRole('button', { name: 'Set it up Stairs' }).click();
	await expect(page.getByText('Setting it up.')).toBeVisible();
	await page.goto('/#/');
	const isRunning = async () => {
		const all: Shown[] = await read(request, '/api/v2/integrations');
		return all.some(({ devices }) => devices?.some(({ state }) => state === 'restarting'));
	};
	await expect.poll(isRunning, { timeout: 40_000 }).toBe(false);
	await page.goto(`/#/integrations/${id}`);
	await expect(page.getByRole('alert')).toContainText('light.gc.col');
});

test('a WLED that was found is added there, and gets the sound', async ({ page, request }) => {
	await answerFound(page, {
		items: [
			foundEntry({
				key: 'a',
				type: 'wled',
				name: STAIRS.name,
				address: STAIRS.ip_address,
				add: STAIRS
			}),
			foundEntry({ key: 'b', type: 'lifx', name: 'Bulb', address: '127.0.0.14' })
		]
	});
	await page.goto(`/#/integrations/${await send(request, [])}`);
	await expect(page.getByText('LedFx has no WLED yet.')).toBeVisible();
	await expect(page.getByText('Bulb')).toBeHidden();
	await page.getByRole('button', { name: 'Add Stairs' }).click();
	await expect(page.getByRole('checkbox', { name: 'Stairs' })).toBeChecked();
	await expect.poll(async () => (await settings(request)).device_ids).toHaveLength(1);
});
