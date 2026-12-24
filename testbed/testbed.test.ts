import assert from 'node:assert/strict';
import { test } from 'node:test';
import { problems } from './testbed.ts';

const FINE = { ledfxDir: '/ledfx', isCheckout: true, portsTaken: [], lacksKey: false };

test('nothing to do when all is there', () => {
	assert.deepEqual(problems(FINE), []);
});

test('says what is missing, all of it at once', () => {
	assert.deepEqual(problems({ ...FINE, isCheckout: false, portsTaken: [18080] }), [
		'/ledfx is not a LedFx checkout: set LEDFX_DIR to one.',
		'Something else uses port 18080 on this machine: stop it first.'
	]);
	assert.match(problems({ ...FINE, lacksKey: true })[0]!, /^Soloist needs a key/);
});
