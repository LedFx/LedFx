import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { classicAddress } from './classic';

beforeEach(() => sessionStorage.clear());
afterEach(() => vi.restoreAllMocks());

/** What LedFx's page at callback/ leaves behind. */
const logIn = () => sessionStorage.setItem('ledfx-classic-login', '1');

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

test('in a folder of another server its addresses stay here, as it would be blank', () => {
	expect(classicAddress('#/user', false)).toBeUndefined();
});

test('a Spotify login ends on the classic page, once', () => {
	logIn();
	expect(classicAddress('#/Integrations')).toBe('classic/#/Integrations');
	expect(classicAddress('#/Integrations')).toBeUndefined();
});

test('a browser that keeps nothing opens this page too', () => {
	const off = () => {
		throw new DOMException('Storage is off', 'SecurityError');
	};
	vi.spyOn(window, 'sessionStorage', 'get').mockImplementation(off);
	expect(classicAddress('#/Integrations')).toBeUndefined();
	expect(classicAddress('#/user')).toBe('classic/#/user');
});

test('someone who goes elsewhere after a login stays here', () => {
	logIn();
	expect(classicAddress('#/scenes')).toBeUndefined();
	expect(classicAddress('#/Integrations')).toBeUndefined();
});
