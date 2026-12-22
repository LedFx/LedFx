import { m } from '../paraglide/messages.js';
import type { Problem } from './types';

/** A request that LedFx refused, or that never reached it (status 0). */
export class ApiError extends Error {
	readonly status: number;
	/** The reasons by setting, when settings were refused. */
	readonly fields: Readonly<Record<string, string>>;
	/** As LedFx gave them, for what needs the whole way to a value. */
	readonly errors: NonNullable<Problem['errors']>;

	constructor(
		status: number,
		message: string,
		fields: Record<string, string> = {},
		errors: NonNullable<Problem['errors']> = []
	) {
		super(message);
		this.errors = errors;
		this.name = 'ApiError';
		this.status = status;
		this.fields = fields;
	}

	static fromAnswer(status: number, body: unknown): ApiError {
		if (!isProblem(body)) return new ApiError(status, unexplained(status));
		// A refused setting is at ["body", "speed"], or in a part of the body, such as
		// ["body", "config", "speed"]. One of a segment is at ["body", "segments", 0, "end"], and
		// becomes "segments.0".
		const fields = Object.fromEntries(
			(body.errors ?? [])
				.filter(({ loc }) => loc.length > 1)
				.map(({ loc: [, part, key], msg }) => [
					part === 'segments' ? `segments.${key}` : String(typeof key === 'string' ? key : part),
					msg
				])
		);
		return new ApiError(status, body.detail || body.title, fields, body.errors ?? []);
	}
}

const unexplained = (status: number) => m.errors_unexplained({ status });

export function messageOf(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function isProblem(body: unknown): body is Problem {
	return typeof body === 'object' && body !== null && 'title' in body && 'detail' in body;
}
