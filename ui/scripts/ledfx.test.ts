// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ledfxPython } from './ledfx.ts';

let dir: string;

beforeEach(() => {
	dir = mkdtempSync(join(tmpdir(), 'ledfx-ui-test-'));
	mkdirSync(join(dir, '.venv'));
	mkdirSync(join(dir, 'ledfx'));
	writeFileSync(join(dir, 'ledfx/__main__.py'), '');
	vi.stubEnv('LEDFX_DIR', dir);
});

afterEach(() => {
	vi.unstubAllEnvs();
	rmSync(dir, { recursive: true, force: true });
});

test.each([
	['win32', '.venv/Scripts/python.exe'],
	['linux', '.venv/bin/python'],
	['darwin', '.venv/bin/python']
] as const)("finds LedFx's Python on %s", (platform, python) => {
	expect(ledfxPython(platform)).toBe(join(dir, python));
});
