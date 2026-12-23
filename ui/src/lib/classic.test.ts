import { expect, test } from 'vitest';
import { classicAddress } from './classic';

test.each([
	'#/visualiser',
	'#/YZflow',
	'#/reactflow',
	'#/graph/wled-shelf',
	'#/user',
	'#/User',
	'#/connect/spotify',
	'#/visualiser?fullscreen'
])('%s is only on the classic page', (hash) => {
	expect(classicAddress(hash)).toBe(`classic/${hash}`);
});

test.each([
	'',
	'#/',
	'#/Scenes',
	'#/scenes',
	'#/Integrations',
	'#/lights/user',
	'#/nothing',
	'#/%E0%A4%A'
])('"%s" stays here', (hash) => {
	expect(classicAddress(hash)).toBeUndefined();
});
