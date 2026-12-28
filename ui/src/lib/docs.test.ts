import { expect, test } from 'vitest';
import { docsUrl } from './docs';

test.each([
	['3.0.0', true, 'stable'],
	['3.0.0rc1', true, 'latest'],
	['3.0.0', false, 'latest']
])('the guide for %s, released: %s, is %s', (version, is_release, which) => {
	expect(docsUrl({ version, is_release }, 'privacy.html')).toBe(
		`https://docs.ledfx.app/en/${which}/privacy.html`
	);
});

test('without word from LedFx yet, it is the newest', () => {
	expect(docsUrl(undefined)).toBe('https://docs.ledfx.app/en/latest/');
});
