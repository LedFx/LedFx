import { connectToBroker, publish } from './broker.ts';
import { expect, test } from './fixtures.ts';

test('a message starts a scene, and one for a scene that isn’t there does nothing', async ({
	page,
	ledfx,
	wall
}) => {
	const shelf = await ledfx.addShelf();
	await ledfx.addScene('Evening', shelf, '#00ff00');
	const morning = await ledfx.addScene('Morning', shelf, '#ff0000');
	await connectToBroker(page, 'mqtt', { Topic: 'ledfx' });
	publish('Evening');
	await wall.becomes('ddp', 50, '#00ff00');
	publish('nothing-like-it');
	// It is still as it was some time later.
	await new Promise((done) => setTimeout(done, 1000));
	expect((await ledfx.light(shelf)).active).toBe(true);
	await wall.becomes('ddp', 50, '#00ff00');
	publish(morning.id);
	await wall.becomes('ddp', 50, '#ff0000');
});
