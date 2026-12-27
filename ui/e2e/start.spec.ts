import { startLedfx } from '../scripts/ledfx.ts';
import { expect, test } from './fixtures/ledfx';

test('a LedFx whose port is taken is not mistaken for the one that has it', async ({ ledfx }) => {
	// Two workers may find the same free port. Each would use, and then stop, the LedFx of one.
	await expect(startLedfx({ port: ledfx.port })).rejects.toThrow('Something is running on port');
});
