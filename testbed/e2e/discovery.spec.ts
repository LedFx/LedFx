import { COLOUR, expect, type LedFx, test } from './fixtures.ts';

test('the search finds a WLED on the network, and its light can be used', async ({
	page,
	ledfx,
	wall
}) => {
	await page.goto('/#/add-device');
	await page.getByRole('button', { name: 'Search' }).click();
	await page.getByRole('button', { name: 'Add Wall WLED' }).click({ timeout: 30_000 });
	await expect(page.getByRole('link', { name: 'Added. Open Wall WLED' })).toBeVisible();

	await page.getByRole('link', { name: 'Lights' }).click();
	await page.getByRole('link', { name: /Wall WLED/ }).click();
	await expect(page.getByText('100 pixels on')).toBeVisible();
	const virtuals: { id: string; name: string }[] = await ledfx.call('GET', '/api/v2/virtuals');
	const light = virtuals.find(({ name }) => name === 'Wall WLED')!.id;
	await ledfx.setEffect(light, 'single_color', { color: '#00ff00', brightness: 1 });
	await wall.becomes('ddp', 100, '#00ff00');
});

/** Searches, which is a job in LedFx, and gives what it found. */
async function search(ledfx: LedFx, type: string, server?: object) {
	const { id } = await ledfx.call('POST', `/api/v2/discovery/${type}`, server);
	const job = () => ledfx.call('GET', `/api/v2/jobs/${id}`);
	// A search that the UI started in the test before may still run, and is then the one answered.
	await expect.poll(async () => (await job()).status, { timeout: 45_000 }).toBe('succeeded');
	return (await job()).result;
}

test('LedFx finds a LIFX by asking everyone, and lists what OpenRGB has', async ({ ledfx }) => {
	// It waits 30 seconds for answers otherwise.
	await ledfx.call('PATCH', '/api/v2/config', { lifx_discovery_timeout: 3 });
	try {
		const lifx = await search(ledfx, 'lifx');
		expect(lifx).toMatchObject([{ device_id: null }]);
		// The search doesn't say what kind it is: the device that is made of its answer does.
		const [{ type, config }] = lifx;
		const { config: added } = await ledfx.call('POST', '/api/v2/devices', { type, config });
		expect(added.lifx_type).toBe('strip');
	} finally {
		await ledfx.call('PATCH', '/api/v2/config', { lifx_discovery_timeout: 30 });
	}
	const openrgb = await search(ledfx, 'openrgb', { ip_address: 'openrgb', port: 6742 });
	expect(openrgb).toMatchObject([{ name: 'Keyboard' }]);
});

test('a Nanoleaf gives its token, and takes colours with it', async ({ ledfx, wall }) => {
	const place = { ip_address: 'wall', port: 16021 };
	const { auth_token } = await ledfx.call('POST', '/api/get_nanoleaf_token', place);
	expect(auth_token).toMatch(/^\w{32}$/);
	const id = await ledfx.addDevice('nanoleaf', { name: 'Panels', ...place, auth_token });
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#00ff00' });
	await wall.becomes('nanoleaf', 9, '#00ff00');
});
