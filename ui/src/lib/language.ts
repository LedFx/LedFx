// The language of the page: what somebody chose in this browser, or else what the browser asks for.
// main.ts imports it first, before anything has asked for a text.
import { getLocale, isLocale, locales, overwriteGetLocale } from './paraglide/runtime.js';

type Locale = (typeof locales)[number];
const KEY = 'ledfx-ui:language';

const chosen = stored();
if (isLocale(chosen)) overwriteGetLocale(() => chosen);
document.documentElement.lang = getLocale();

function stored(): string | null {
	try {
		return localStorage.getItem(KEY);
	} catch {
		return null; // storage is off
	}
}

/** Keeps it for the next time the page loads. False when this browser keeps nothing. */
export function keepLanguage(language: Locale): boolean {
	try {
		localStorage.setItem(KEY, language);
	} catch {
		return false;
	}
	return stored() === language;
}
