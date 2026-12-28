// The answers to LedFx's searches, so that a test never looks at a network or a USB port.
import type { Page, WebSocketRoute } from '@playwright/test';
import type { components } from '../../src/lib/api/generated/v2';
import { sendMeasured } from './frame-rate';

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

/** A page has one of these: a second one would take the websocket from the first. */
const tellers = new WeakMap<Page, Promise<(resource: string, id: string | null) => void>>();

/** Says for LedFx, over its websocket, that something has changed. Gives the call that does. */
export function noticesOf(page: Page) {
	if (!tellers.has(page)) tellers.set(page, routeNotices(page));
	return tellers.get(page)!;
}

type Answer = Parameters<typeof sendMeasured>[2];
const measured = new WeakMap<Page, Answer>();

/** Makes up how fast a light is, on a page that has noticesOf. */
export const measureToo = (page: Page, answer: Answer) => void measured.set(page, answer);

/** Of the pages whose LedFx is gone. */
const alone = new WeakSet<Page>();
const sockets = new WeakMap<Page, WebSocketRoute>();

/** The connection breaks, and LedFx isn't there until the returned function is called. After noticesOf. */
export async function goAway(page: Page): Promise<() => void> {
	alone.add(page);
	await sockets.get(page)!.close();
	return () => alone.delete(page);
}

async function routeNotices(page: Page) {
	let tell: (resource: string, id: string | null) => void = () => {};
	await page.routeWebSocket('**/api/v2/websocket', (socket) => {
		if (alone.has(page)) return void socket.close();
		sockets.set(page, socket);
		const server = socket.connectToServer();
		let timer: ReturnType<typeof setInterval>;
		socket.onClose(() => {
			clearInterval(timer);
			void server.close();
		});
		socket.onMessage((message) => {
			const { type, id } = JSON.parse(String(message));
			const answer = measured.get(page);
			if (answer && type === 'subscribe_virtual_diagnostics') {
				clearInterval(timer);
				timer = sendMeasured(socket, id, answer);
				return;
			}
			if (type === 'subscribe_changes') {
				tell = (resource, changed) => {
					const changes = [{ resource, id: changed, change: 'changed' }];
					socket.send(JSON.stringify({ type: 'changes', id, changes }));
				};
			}
			server.send(message);
		});
		server.onMessage((message) => socket.send(message));
	});
	return (resource: string, id: string | null) => tell(resource, id);
}

type FoundAnswer = components['schemas']['FoundDevices'];
export type FoundEntry = FoundAnswer['items'][number];

/** Something that LedFx found by itself. */
export const foundEntry = (entry: Partial<FoundEntry> & Pick<FoundEntry, 'key' | 'type'>) =>
	({
		kind: 'device',
		name: entry.key,
		address: null,
		next_step: 'add',
		add: {},
		device_id: null,
		device_count: null,
		ignored: false,
		...entry
	}) satisfies FoundEntry;

/**
 * Answers for LedFx what it found by itself, and keeps what is ignored. Gives the call that changes
 * the answer, which LedFx then tells the page.
 */
export async function answerFound(page: Page, start: Partial<FoundAnswer>) {
	let now: FoundAnswer = {
		state: 'listening',
		reason: null,
		message: null,
		searching: false,
		items: [],
		...start
	};
	const tell = await noticesOf(page);
	const change = (next: Partial<FoundAnswer>) => {
		now = { ...now, ...next };
		tell('found_device', null);
	};
	await page.route('**/api/v2/found-devices', (route) => route.fulfill({ json: now }));
	await page.route('**/api/v2/found-devices/*', async (route) => {
		const key = decodeURIComponent(route.request().url().split('/').pop()!);
		const entry = now.items.find((each) => each.key === key)!;
		const json = { ...entry, ...route.request().postDataJSON() };
		await route.fulfill({ json });
		change({ items: now.items.map((each) => (each === entry ? json : each)) });
	});
	return change;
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
	const tell = await noticesOf(page);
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
			setInterval(() => tell('job', type), TELL_MS)
		);
	});
	await page.route('**/api/v2/jobs/*', async (route) => {
		const answer = job(route.request().url().split('/').pop()!, true);
		if (answer.status !== 'running') hush(answer.id);
		await route.fulfill({ json: answer });
	});
	return asked;
}
