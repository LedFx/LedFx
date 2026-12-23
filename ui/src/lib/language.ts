// The language of the page: what somebody chose in this browser, or else what the browser asks for.
// main.ts imports it first, before anything has asked for a text.
import { getLocale, isLocale, locales, overwriteGetLocale } from './paraglide/runtime.js';
import { readStored, store } from './stored';

type Locale = (typeof locales)[number];
const KEY = 'ledfx-ui:language';

const chosen = readStored(KEY);
if (isLocale(chosen)) overwriteGetLocale(() => chosen);
document.documentElement.lang = getLocale();

/** Keeps it for the next time the page loads. False when this browser keeps nothing. */
export function keepLanguage(language: Locale): boolean {
	store(KEY, language);
	return readStored(KEY) === language;
}
