import { expect, inside, isRunning, test } from './fixtures.ts';

/** What Soloist says to a program on LedFx's computer that connects. */
function greeting() {
	const script = `
import asyncio, aiohttp
async def main():
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:9090") as socket:
            print(await socket.receive_str(timeout=5))
asyncio.run(main())`;
	return JSON.parse(inside('ledfx', ['/env/bin/python', '-c', script]));
}

test.beforeEach(() => test.skip(!isRunning('soloist'), 'It runs after "npm run up -- soloist".'));

test('Soloist is there for LedFx, as if it ran on the same computer', () => {
	expect(greeting()).toMatchObject({ type: 'auth_state', device_name: 'LedFx' });
});
