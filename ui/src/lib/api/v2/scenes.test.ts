import { beforeEach, expect, test, vi } from 'vitest';
import type { SceneId } from '../types';
import { v2 } from '../http';
import { setScenePicture } from './scenes';

vi.mock('../http');

beforeEach(() => {
	vi.mocked(v2.PATCH).mockReset();
});

test('no picture is null, and not an empty path', async () => {
	await setScenePicture('a' as SceneId, 'my cat.png');
	await setScenePicture('a' as SceneId, '');
	const bodies = vi.mocked(v2.PATCH).mock.calls.map((call) => (call[1] as { body: unknown }).body);
	expect(bodies).toEqual([{ image: 'my cat.png' }, { image: null }]);
});
