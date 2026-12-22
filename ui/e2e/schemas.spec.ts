// The unit tests make a form of every schema in api/schemas.json. An old copy would prove nothing.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, read, test } from './fixtures/ledfx';

test('the schemas that the unit tests use are those of this LedFx', async ({ request }) => {
	const saved = readFileSync(resolve(import.meta.dirname, '../api/schemas.json'), 'utf8');
	// As api-pull.ts does: nobody's home network belongs in the copy.
	const now = JSON.stringify(await read(request, '/api/v2/schemas')).replace(
		/\b192\.168\.\d+\.\d+\b/g,
		'192.0.2.1'
	);
	expect(JSON.parse(now), 'run "npm run api:pull" in ui/').toEqual(JSON.parse(saved));
});
