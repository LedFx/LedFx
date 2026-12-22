import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

/** What a device makes up once, and still knows after its power was gone. */
export function remembered<Value>(name: string, make: () => Value): Value {
	const file = join(tmpdir(), `wall-${name}.json`);
	if (!existsSync(file)) writeFileSync(file, JSON.stringify(make()));
	return JSON.parse(readFileSync(file, 'utf8'));
}
