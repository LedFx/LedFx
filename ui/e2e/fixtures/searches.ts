// The answers to LedFx's searches, so that a test never looks at a network or a USB port.
import type { Page } from '@playwright/test';
import type { components } from '../../src/lib/api/generated/v2';

type Job = components['schemas']['Job'];

export interface Search {
	result?: object[];
	/** Why it failed. */
	problem?: string;
	/** Somebody else cancelled it. */
	stopped?: boolean;
	/** It goes on until this is true. */
	done?: () => boolean;
}

/** As often as a search of this file tells that it has news. */
const TELL_MS = 200;

/**
 * Says for LedFx, over its websocket, that a job has changed. Gives the call that does.
 */
async function jobNotices(page: Page) {
	let tell: (id: string) => void = () => {};
	await page.routeWebSocket('**/api/v2/websocket', (socket) => {
		const server = socket.connectToServer();
		socket.onMessage((message) => {
			const { type, id } = JSON.parse(String(message));
			if (type === 'subscribe_changes') {
				tell = (job) => {
					const changes = [{ resource: 'job', id: job, change: 'changed' }];
					socket.send(JSON.stringify({ type: 'changes', id, changes }));
				};
			}
			server.send(message);
		});
		server.onMessage((message) => socket.send(message));
	});
	return (id: string) => tell(id);
}

/**
 * Answers every search and its job. A type that isn't named finds nothing. Gives the body of each
 * search that was asked for, by type.
 */
export async function answerSearches(page: Page, searches: Record<string, Search>) {
	const asked: Record<string, unknown[]> = {};
	const job = (type: string, ended: boolean) => {
		const { result = [], problem, stopped, done = () => true } = searches[type] ?? {};
		const over = ended && done();
		return {
			id: type,
			// A later LedFx can have kinds of its own, which a test of the page makes up.
			kind: `discover-${type}` as Job['kind'],
			status: over ? (stopped ? 'cancelled' : problem ? 'failed' : 'succeeded') : 'running',
			can_cancel: true,
			// What was found is each test's own.
			result: (over || searches[type]?.done ? result : []) as Job['result'],
			problem:
				over && problem
					? {
							status: 503,
							title: 'Unavailable',
							detail: problem,
							type: 'about:blank',
							instance: `/api/v2/jobs/${type}`
						}
					: null
		} satisfies Job;
	};
	const tell = await jobNotices(page);
	/** Of the searches that have not been read to their end. */
	const telling = new Map<string, ReturnType<typeof setInterval>>();
	const hush = (type: string) => clearInterval(telling.get(type));
	page.on('close', () => [...telling.keys()].forEach(hush));
	await page.route('**/api/v2/discovery/*', async (route) => {
		const type = route.request().url().split('/').pop()!;
		(asked[type] ??= []).push(route.request().postDataJSON());
		await route.fulfill({ status: 202, json: job(type, false) });
		hush(type);
		telling.set(
			type,
			setInterval(() => tell(type), TELL_MS)
		);
	});
	await page.route('**/api/v2/jobs/*', async (route) => {
		const answer = job(route.request().url().split('/').pop()!, true);
		if (answer.status !== 'running') hush(answer.id);
		await route.fulfill({ json: answer });
	});
	return asked;
}
