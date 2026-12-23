import createClient from 'openapi-fetch';
import { m } from '../paraglide/messages.js';
import { baseLocale, getLocale } from '../paraglide/runtime.js';
import { ROOT } from './address';
import { ApiError } from './errors';
import type { paths } from './generated/v2';
import { inLanguage, sentenceIn, type Sentences } from './sentences';

export const v2 = createClient<paths>({ baseUrl: ROOT });

interface Answer<Data> {
	data?: Data;
	error?: unknown;
	response: Response;
}

/** What to ask LedFx for its schemas with: their texts come in the language of the page. */
export const inPageLanguage = () =>
	getLocale() === baseLocale ? undefined : { language: getLocale() };

let asked: Promise<Sentences> | undefined;
/** LedFx's sentences in the language of the page. LedFx may not have it: then there are none. */
function sentences(): Promise<Sentences> {
	const params = { path: { language: getLocale() } };
	asked ??= v2.GET('/api/v2/translations/{language}', { params }).then(
		({ data }) => data?.messages ?? {},
		() => {
			asked = undefined; // no answer came: the next one asks again
			return {};
		}
	);
	return asked;
}

const translated = async <Data>(data: Data) =>
	getLocale() === baseLocale ? data : inLanguage(data, await sentences(), getLocale());

/** One of LedFx's texts by its key. Undefined when it isn't translated. */
export const textOf = async (key: string) =>
	getLocale() === baseLocale ? undefined : sentenceIn(await sentences(), getLocale(), key);

/** The data of an answer. Throws an ApiError for a refusal, or when none came. */
export async function answer<Data>(request: Promise<Answer<Data>>): Promise<Data> {
	const { data, error, response } = await request.catch(() => {
		throw new ApiError(0, m.errors_no_answer());
	});
	if (!response.ok) throw ApiError.fromAnswer(response.status, await translated(error));
	return translated(data as Data);
}
