import { beforeEach, expect, test, vi } from 'vitest';
import type { SceneId } from '../types';
import { v2 } from '../http';
import { pictureOf, setScenePicture } from './scenes';

vi.mock('../http');

beforeEach(() => {
	vi.mocked(v2.PATCH).mockReset();
});

test.each([
	['image:file:///my cat.png', 'my cat.png'],
	['image:builtin://skull.gif', 'builtin://skull.gif'],
	['image:https://example.com/picture?id=1', 'https://example.com/picture?id=1'],
	['parties/cat.webp', 'parties/cat.webp'],
	['https://example.com/cat', 'https://example.com/cat'],
	// The names of icons.
	['Wallpaper', ''],
	['mdi:party-popper', ''],
	['yz:logo2', ''],
	['', '']
])('the picture of a scene with "%s" is "%s"', (image, picture) => {
	expect(pictureOf(image)).toBe(picture);
});

test('a picture is written so that the classic page shows it too, and none as it has it', async () => {
	await setScenePicture('a' as SceneId, 'my cat.png');
	await setScenePicture('a' as SceneId, '');
	const bodies = vi.mocked(v2.PATCH).mock.calls.map((call) => (call[1] as { body: unknown }).body);
	expect(bodies).toEqual([{ image: 'image:my cat.png' }, { image: 'Wallpaper' }]);
});
