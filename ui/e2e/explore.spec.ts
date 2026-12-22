import { expect, lights, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';

test('Explore shows what LedFx can do, what is in use, and the way there', async ({
	page,
	request
}) => {
	await page.goto('/#/');
	// The first steps have a link with this name too.
	await page.getByRole('navigation').getByRole('link', { name: 'Explore' }).click();
	await expect(page.getByRole('heading', { name: 'Explore', level: 1 })).toBeVisible();
	const feature = (name: string) =>
		page.getByRole('listitem').filter({ has: page.getByRole('link', { name, exact: true }) });
	await expect(feature('Scenes')).not.toContainText('You use this');
	// From LedFx's schemas.
	await expect(feature('Home Assistant')).toContainText('appear in Home Assistant');

	const scene = await addScene(request, 'Explored', SHELF, 'rainbow');
	await expect(feature('Scenes')).toContainText('You use this');
	await removeScene(request, scene);

	await page.getByRole('link', { name: 'Colour pads', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Colour pads', level: 1 })).toBeVisible();
	await page.goBack();
	await page.getByRole('link', { name: 'Effects', exact: true }).click();
	const [first] = await lights(request);
	await expect(page.getByRole('heading', { name: first!.name, level: 1 })).toBeVisible();
});
