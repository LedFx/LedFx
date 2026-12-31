import texts from '../../ui/messages/en.json' with { type: 'json' };

type Texts = typeof texts;
/** The texts of one form. One that depends on a number has several. */
type Key = { [K in keyof Texts]: Texts[K] extends string ? K : never }[keyof Texts];

/**
 * What the web page says, by the key of its text. Its own functions for that exist only once it is
 * built, and most of the tests here do without the page.
 */
export function say(key: Key, values: Record<string, string | number> = {}): string {
	return texts[key].replace(/\{(\w+)\}/g, (_, name: string) => String(values[name]));
}
