import { expect, SHELF, test, read } from './fixtures/ledfx';

test('use a preset, change it, save it, rename it, remove it', async ({ page, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: 'Presets' });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	await expect(preset('Default')).toHaveAttribute('aria-pressed', 'true');

	await preset('Cascade').click();
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'true');
	await expect(preset('Default')).toHaveAttribute('aria-pressed', 'false');

	// Settings between two steps of a slider stay as they are.
	await expect(page.getByRole('spinbutton', { name: 'Frequency' })).toHaveValue('0.32');

	// A change makes it something else, which can be saved.
	const speed = page.getByRole('spinbutton', { name: 'Speed' });
	await speed.fill('7');
	await speed.press('Enter');
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'false');
	await presets.getByRole('button', { name: 'Save as preset' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Quick');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(preset('Quick')).toHaveAttribute('aria-pressed', 'true');

	// The same name again replaces it, and says so first. Also after a rename.
	await presets.getByRole('button', { name: 'Rename Quick' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Fast');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(preset('Fast')).toBeVisible();
	await speed.fill('8');
	await speed.press('Enter');
	await presets.getByRole('button', { name: 'Save as preset' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('fast');
	await expect(page.getByText('You have a preset with this name.')).toBeVisible();
	await page.getByRole('button', { name: 'Replace', exact: true }).click();
	await expect(preset('Fast')).toHaveAttribute('aria-pressed', 'true');
	await preset('Default').click();
	await preset('Fast').click();
	await expect(speed).toHaveValue('8');
	await expect(presets.getByRole('button', { name: /^fast$/i })).toHaveCount(1);
	await presets.getByRole('button', { name: 'Rename Fast' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Quicker');
	await page.getByRole('button', { name: 'Save', exact: true }).click();

	// One of your own can't be renamed to another's name.
	await presets.getByRole('button', { name: 'Save as preset' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Slower');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await presets.getByRole('button', { name: 'Rename Slower' }).click();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
	await page.getByRole('textbox', { name: 'Name' }).fill('quicker');
	await expect(page.getByText('This name is taken.')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
	await page.getByRole('button', { name: 'Cancel' }).click();
	await presets.getByRole('button', { name: 'Remove Slower' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
	await preset('Quicker').click();

	// Renamed elsewhere.
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	const all: { id: string; name: string }[] = await (
		await request.get(`/api/v2/effects/${type}/presets`)
	).json();
	const { id } = all.find(({ name }) => name === 'Quicker')!;
	await request.patch(`/api/v2/effects/${type}/presets/${id}`, { data: { name: 'Quickest' } });
	await presets.getByRole('button', { name: 'Remove Quickest' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
	await expect(preset('Quickest')).toBeHidden();

	await preset('Default').click();
	await expect(speed).toHaveValue('1');
});

test('of two presets that are alike, the one that was chosen can be removed', async ({
	page,
	request
}) => {
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: 'Presets' });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	for (const name of ['Party', 'Party again']) {
		const answer = await request.post(`/api/v2/effects/${type}/presets`, {
			data: { name, config: { speed: 6 } }
		});
		expect(answer.status()).toBe(201);
	}
	await preset('Party again').click();
	await expect(preset('Party again')).toHaveAttribute('aria-pressed', 'true');
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'false');
	for (const name of ['Party again', 'Party']) {
		await preset(name).click();
		await presets.getByRole('button', { name: `Remove ${name}` }).click();
		await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
		await expect(preset(name)).toBeHidden();
	}
	await preset('Default').click();
	await expect(preset('Default')).toHaveAttribute('aria-pressed', 'true');
});
