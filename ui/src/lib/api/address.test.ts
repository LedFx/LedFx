import { expect, test } from 'vitest';
import { folderOf, websocketUrl } from './address';

test.each([
	['/', ''],
	['/index.html', ''],
	['/api/hassio_ingress/Ab-1/', '/api/hassio_ingress/Ab-1']
])('LedFx of the page %s is at "%s"', (pathname, folder) => {
	expect(folderOf(pathname)).toBe(folder);
});

test('the websocket is as secure as the page, and in its folder', () => {
	const at = (address: string) => websocketUrl('/api/websocket', new URL(address) as never);
	expect(at('http://pi:8888/')).toBe('ws://pi:8888/api/websocket');
	expect(at('https://home.example/ledfx/#/scenes')).toBe(
		'wss://home.example/ledfx/api/websocket'
	);
});
