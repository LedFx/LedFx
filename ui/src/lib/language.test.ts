import { afterEach, expect, test, vi } from 'vitest';
import { keepLanguage } from './language';

afterEach(() => {
	vi.restoreAllMocks();
	localStorage.clear();
});

test('only a language that somebody chose is kept', () => {
	expect(document.documentElement.lang).toBe('en');
	expect(localStorage).toHaveLength(0);
	expect(keepLanguage('en')).toBe(true);
	expect(localStorage).toHaveLength(1);
});

test('says when the browser keeps nothing', () => {
	vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
		throw new DOMException('Storage is off', 'SecurityError');
	});
	expect(keepLanguage('en')).toBe(false);
});
