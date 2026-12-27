import { expect, read, test } from './fixtures/ledfx';

test('a LedFx that can’t write its config says only that, until it can again', async ({
	page,
	request
}) => {
	const system = await read(request, '/api/v2/system');
	const config_error = 'The disk is full, so LedFx can’t save your changes.';
	let isFull = true;
	await page.route('**/api/v2/system', (route) =>
		route.request().method() === 'GET'
			? route.fulfill({ json: isFull ? { ...system, config_error } : system })
			: route.fallback()
	);
	await page.goto('/#/');
	const notice = page.getByRole('main').getByText(config_error, { exact: true });
	await expect(notice).toBeVisible();
	// To import a config or to start over would lose what is not saved.
	await expect(notice.getByRole('link')).toHaveCount(0);
	await expect(page.getByText('couldn’t read its config')).toBeHidden();

	isFull = false;
	await request.patch('/api/v2/system', { data: { sending_paused: true } });
	await expect(notice).toBeHidden();
	await request.patch('/api/v2/system', { data: { sending_paused: false } });
});
