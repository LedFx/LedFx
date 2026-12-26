// The lights that the classic page makes for a Blender: its mask, foreground and background.
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';

const ICONS = { mask: 'mdi:guy-fawkes-mask', foreground: 'mdi:star', background: 'mdi:wallpaper' };

test('the helpers of a Blender are apart from the lights, and no choice where lights are meant', async ({
	page,
	request
}) => {
	await page.goto('/#/');
	const summary = page.getByText(/^\d+ of \d+ lights are on$/);
	const before = await summary.innerText();

	const made: string[] = [];
	for (const [role, icon_name] of Object.entries(ICONS)) {
		const config = { name: `Matrix-${role}`, icon_name, pixel_count: 20 };
		const answer = await request.post('/api/v2/devices', { data: { type: 'dummy', config } });
		expect(answer.ok()).toBe(true);
		made.push((await answer.json()).id);
	}
	const group = page.getByRole('button', { name: 'Used by Blender (3)' });
	await expect(group).toBeVisible();
	await expect(summary).toHaveText(before);
	const mask = page.getByRole('link', { name: 'Matrix-mask' });
	await expect(mask).toBeHidden();
	await group.click();
	await expect(mask).toBeVisible();
	expect(await faults(page)).toEqual([]);

	// A set of pads is for lights. A scene keeps what a Blender needs.
	const shelf = page.getByRole('checkbox', { name: 'Shelf strip' });
	const helper = page.getByRole('checkbox', { name: 'Matrix-mask' });
	await page.goto('/#/pads');
	await page.getByRole('button', { name: 'New set of pads' }).click();
	await expect(shelf).toBeVisible();
	await expect(helper).toBeHidden();
	await page.keyboard.press('Escape');
	await page.goto('/#/scenes');
	await page.getByRole('button', { name: 'Save as scene' }).first().click();
	await expect(helper).toBeVisible();
	await page.keyboard.press('Escape');

	// Whoever gives one a name of their own has a light.
	const lights: { id: string; name: string }[] = await read(request, '/api/v2/virtuals');
	const { id } = lights.find(({ name }) => name === 'Matrix-mask')!;
	await request.patch(`/api/v2/virtuals/${id}`, { data: { config: { name: 'Window' } } });
	await page.goto('/#/');
	await expect(page.getByRole('button', { name: 'Used by Blender (2)' })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Window' })).toBeVisible();

	for (const device of made) await request.delete(`/api/v2/devices/${device}`);
	await expect(page.getByRole('button', { name: /^Used by Blender/ })).toBeHidden();
	await expect(summary).toHaveText(before);
});
