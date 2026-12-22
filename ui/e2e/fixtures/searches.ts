// The answers to LedFx's searches, so that a test never looks at a network or a USB port.
import type { Page } from '@playwright/test';

export interface Search {
	result?: object[];
	/** Why it failed. */
	problem?: string;
	/** It goes on until this is true. */
	done?: () => boolean;
}

/**
 * Answers every search and its job. A type that isn't named finds nothing. Gives the body of each
 * search that was asked for, by type.
 */
export async function answerSearches(page: Page, searches: Record<string, Search>) {
	const asked: Record<string, unknown[]> = {};
	const job = (type: string, ended: boolean) => {
		const { result = [], problem, done = () => true } = searches[type] ?? {};
		const over = ended && done();
		return {
			id: type,
			kind: `discover-${type}`,
			status: over ? (problem ? 'failed' : 'succeeded') : 'running',
			result: over || searches[type]?.done ? result : [],
			problem: over && problem ? { status: 503, detail: problem } : null
		};
	};
	await page.route('**/api/v2/discovery/*', async (route) => {
		const type = route.request().url().split('/').pop()!;
		(asked[type] ??= []).push(route.request().postDataJSON());
		await route.fulfill({ status: 202, json: job(type, false) });
	});
	await page.route('**/api/v2/jobs/*', async (route) => {
		await route.fulfill({ json: job(route.request().url().split('/').pop()!, true) });
	});
	return asked;
}
