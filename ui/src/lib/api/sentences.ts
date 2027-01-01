// What LedFx tells people, in the language of the page. LedFx says it in English, and beside that
// which sentence it is, with the values in it. A sentence that isn't translated stays in English.
import type { components } from './generated/v2';

type Schemas = components['schemas'];

/** By key: a text, or its forms for a number in it. */
export type Sentences = Schemas['Translation']['messages'];
type Values = Schemas['MessageKey']['params'];

/** What a "message" beside one of these is the key of. Any other says it in its own name: "x_message" of "x", or of "x_reason" when there is no "x". */
const TOLD = ['detail', 'reason', 'msg', 'what_to_do', 'cannot_add'];

/** The sentence with its values. Undefined when it isn't translated. */
export function sentenceIn(
	sentences: Sentences,
	language: string,
	key: string,
	values: Values = {}
): string | undefined {
	const found = Object.hasOwn(sentences, key) ? sentences[key] : undefined;
	if (found === undefined) return undefined;
	const formOf = ({ value, forms }: Exclude<typeof found, string>) =>
		forms[new Intl.PluralRules(language).select(Number(values[value]))] ?? forms.other;
	const text = typeof found === 'string' ? found : formOf(found);
	return text?.replace(/\{(\w+)\}/g, (braces, name: string) => String(values[name] ?? braces));
}

/** The same answer of LedFx, with each sentence that is translated in place of its English. */
export function inLanguage<Data>(data: Data, sentences: Sentences, language: string): Data {
	const put = (value: unknown): unknown => {
		if (Array.isArray(value)) return value.map(put);
		if (typeof value !== 'object' || value === null) return value;
		const copy = Object.fromEntries(Object.entries(value).map(([name, each]) => [name, put(each)]));
		const say = (name: string | undefined, key: string, values: Values) => {
			const said = name && copy[name] ? sentenceIn(sentences, language, key, values) : undefined;
			if (said !== undefined) copy[name!] = said;
		};
		for (const [name, each] of Object.entries(value)) {
			if (!isKey(each)) continue;
			const base = name.replace(/_message$/, '');
			const of =
				name === 'message'
					? TOLD.find((told) => told in copy)
					: base in copy
						? base
						: `${base}_reason`;
			say(of, each.key, each.params);
		}
		// A setting that was refused has the key as its type.
		const { type, params } = value as { type?: unknown; params?: Values };
		if ('msg' in copy && typeof type === 'string' && params) say('msg', type, params);
		return copy;
	};
	return put(data) as Data;
}

const isKey = (value: unknown): value is Schemas['MessageKey'] =>
	typeof value === 'object' && value !== null && 'key' in value && 'params' in value;
