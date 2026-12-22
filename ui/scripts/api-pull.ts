// Renews the API snapshot in api/ from LedFx. See docs/design.md, section 8.
//
//   npm run api:pull
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { ledfxDir, ledfxPython } from './ledfx.ts';

const out = resolve(import.meta.dirname, '../api');
const dir = ledfxDir();
mkdirSync(out, { recursive: true });

const save = (name: string, value: unknown, space = '\t') =>
	writeFileSync(join(out, name), JSON.stringify(value, null, space) + '\n');

// The settings schemas: LedFx exports them itself. The same as GET /api/v2/schemas.
execFileSync(
	ledfxPython(),
	['-m', 'ledfx', '--offline', '--dump-v2-schemas', join(out, 'schemas.json')],
	{ env: { ...process.env, PYTHONPATH: dir }, stdio: ['ignore', 'ignore', 'inherit'] }
);
// LedFx's default for a Sendspin server is an address in a home network. Nobody's belongs in here.
const schemas = readFileSync(join(out, 'schemas.json'), 'utf8');
writeFileSync(join(out, 'schemas.json'), schemas.replace(/\b192\.168\.\d+\.\d+\b/g, '192.0.2.1'));

// The last one that changed LedFx itself: one of the UI's own can still get another name.
const commit = execFileSync(
	'git',
	['-C', dir, 'log', '-1', '--format=%H', '--', 'ledfx', 'openapi'],
	{ encoding: 'utf8' }
).trim();
save('SOURCE.json', { repository: 'LedFx/LedFx', commit });
console.log(`API snapshot of LedFx ${commit.slice(0, 9)} saved in api/`);
