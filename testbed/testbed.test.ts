import assert from 'node:assert/strict';
import { test } from 'node:test';
import { problems } from './testbed.ts';

const FINE = { ledfxDir: '/ledfx', isCheckout: true, portsTaken: [], lacksKey: false };

test('nothing to do when all is there', () => {
	assert.deepEqual(problems(FINE), []);
});

test('says what is missing, all of it at once', () => {
	const [folder, port, ...others] = problems({ ...FINE, isCheckout: false, portsTaken: [18080] });
	assert.match(folder!, /\/ledfx\b/);
	assert.match(port!, /\b18080\b/);
	assert.deepEqual(others, []);
	assert.equal(problems({ ...FINE, lacksKey: true }).length, 1);
});
