import { expect, lights, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test('Explore shows what LedFx can do, what is in use, and the way there', async ({
	page,
	request
}) => {
	await page.goto('/#/');
	// The first steps have a link with this name too.
	await page.getByRole('navigation').getByRole('link', { name: m.page_explore() }).click();
	await expect(page.getByRole('heading', { name: m.page_explore(), level: 1 })).toBeVisible();
	const feature = (name: string) =>
		page.getByRole('listitem').filter({ has: page.getByRole('link', { name, exact: true }) });
	const scenes = feature(m.page_scenes());
	await expect(scenes).not.toContainText(m.explore_page_used());
	// From LedFx's schemas.
	await expect(feature(typeName('integration', 'mqtt_hass'))).toBeVisible();

	const scene = await addScene(request, 'Explored', SHELF, 'rainbow');
	await expect(scenes).toContainText(m.explore_page_used());
	await removeScene(request, scene);

	await page.getByRole('link', { name: m.page_venues(), exact: true }).click();
	await expect(page.getByRole('heading', { name: m.page_venues(), level: 1 })).toBeVisible();
	await page.goBack();
	await page.getByRole('link', { name: m.features_effects(), exact: true }).click();
	const [first] = await lights(request);
	await expect(page.getByRole('heading', { name: first!.name, level: 1 })).toBeVisible();
});
