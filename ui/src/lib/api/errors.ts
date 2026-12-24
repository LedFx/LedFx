import { m } from '../paraglide/messages.js';
import { withStop } from '../text';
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
		const errors = body.errors ?? [];
		// LedFx's sentence for refused settings can be a mere count of them.
		const reasons = status === 422 ? reasonsOf(errors.map(({ msg }) => msg)) : undefined;
		return new ApiError(status, reasons || body.detail || body.title, fieldsOf(errors), errors);
	}

	/**
	 * The same refusal with the settings under other names. `names` has LedFx's way to each below
	 * "body", such as "items.*.duration_ms", and the name it gets; "*" stands for one step of any name.
	 */
	renamed(names: Readonly<Record<string, string>>): ApiError {
		const nameOf = (path: (string | number)[]) => {
			for (const [theirs, ours] of Object.entries(names)) {
				const steps = theirs.split('.');
				const fits = (step: string, at: number) =>
					at < path.length && (step === '*' || step === String(path[at]));
				if (steps.every(fits)) return ours.replace('*', String(path[steps.indexOf('*')]));
			}
		};
		const fields = fieldsOf(
			this.errors.map((error) => {
				const name = nameOf(error.loc.slice(1));
				return name === undefined ? error : { ...error, loc: ['body', name] };
			})
		);
		return new ApiError(this.status, this.message, fields, this.errors);
	}
}

/** A refused setting is at ["body", "speed"], or in a part of the body, such as ["body", "config", "speed"]. */
function fieldsOf(errors: NonNullable<Problem['errors']>): Record<string, string> {
	return Object.fromEntries(
		errors
			.filter(({ loc }) => loc.length > 1)
			.map(({ loc: [, part, key], msg }) => [
				// One of a segment is at ["body", "segments", 0, "end"], and becomes "segments.0".
				part === 'segments' ? `segments.${key}` : String(typeof key === 'string' ? key : part),
				msg
			])
	);
}

/** Several reasons as one text, each said once. */
export function reasonsOf(reasons: string[]): string | undefined {
	const each = [...new Set(reasons)];
	return each.length > 1 ? each.map(withStop).join(' ') : each[0];
}

/** For a call that sends settings under other names than its caller has: a refusal uses the caller's. */
export function renaming<T>(names: Readonly<Record<string, string>>, call: Promise<T>): Promise<T> {
	return call.catch((error: unknown) => {
		throw error instanceof ApiError ? error.renamed(names) : error;
	});
}

const unexplained = (status: number) => m.errors_unexplained({ status });

export function messageOf(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function isProblem(body: unknown): body is Problem {
	return typeof body === 'object' && body !== null && 'title' in body && 'detail' in body;
}

/** It may go another time: LedFx didn't answer, or had trouble of its own. */
export const canPass = (error: unknown) =>
	error instanceof ApiError && (error.status === 0 || error.status >= 500);

/** What was asked about is not there any more. */
export const isGone = (error: unknown) => error instanceof ApiError && error.status === 404;
