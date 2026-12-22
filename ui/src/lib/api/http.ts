import createClient from 'openapi-fetch';
import { m } from '../paraglide/messages.js';
import { ROOT } from './address';
import { ApiError } from './errors';
import type { paths } from './generated/v2';

export const v2 = createClient<paths>({ baseUrl: ROOT });

interface Answer<Data> {
	data?: Data;
	error?: unknown;
	response: Response;
}

/** The data of an answer. Throws an ApiError for a refusal, or when none came. */
export async function answer<Data>(request: Promise<Answer<Data>>): Promise<Data> {
	const { data, error, response } = await request.catch(() => {
		throw new ApiError(0, m.errors_no_answer());
	});
	if (!response.ok) throw ApiError.fromAnswer(response.status, error);
	return data as Data;
}
