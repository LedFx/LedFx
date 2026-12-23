// Bridges and servers as LedFx would have them, so that a test needs none.
import type { Page } from '@playwright/test';
import type { components } from '../../src/lib/api/generated/v2';
import { noticesOf } from './searches.ts';

type Schemas = components['schemas'];
export type Hub = Schemas['Hub'];

export const HUE: Hub = {
	id: 'hub_hue',
	type: 'hue',
	name: 'Kitchen bridge',
	address: '192.0.2.20',
	port: 443,
	online: true,
	trouble: null,
	needs_pairing: false,
	device_ids: []
};
export const AWAY: Hub = {
	...HUE,
	online: false,
	needs_pairing: true,
	trouble: {
		code: null,
		reason: 'The bridge doesn’t know LedFx any more.',
		message: null,
		since: '2026-12-01T10:00:00Z'
	}
};

export const area = (name: string, more: Partial<Schemas['AvailableDevice']> = {}) =>
	({
		key: name,
		name,
		light_count: 6,
		led_count: 6,
		device_id: null,
		used_by_another_app: false,
		add: { type: 'hue', hub_id: HUE.id, config: { name, group_name: name } },
		cannot_add: null,
		message: null,
		...more
	}) satisfies Schemas['AvailableDevice'];

export const PRESS = 'Press the round button on the bridge.';

/**
 * Answers for LedFx which hubs it has, what is behind them, and a pairing, which waits for its button
 * until press or fail is called. Gives those, and the paths that were posted to.
 */
export async function answerHubs(
	page: Page,
	start: Hub[],
	behind: Schemas['AvailableDevice'][] = []
) {
	let hubs = start;
	let ended: Partial<Schemas['Job']> = {};
	const posted: string[] = [];
	let refusal: Partial<Schemas['Problem']> | undefined;
	const tell = await noticesOf(page);
	const change = (next: Hub[]) => {
		hubs = next;
		tell('hub', null);
	};
	const job = () =>
		({
			id: 'job_pair',
			kind: 'pair',
			status: 'running',
			can_cancel: true,
			progress: { waiting_for: 'button', what_to_do: PRESS, message: null },
			problem: null,
			result: null,
			...ended
		}) satisfies Schemas['Job'];
	await page.route('**/api/v2/hubs', (route) => route.fulfill({ json: hubs }));
	await page.route('**/api/v2/hubs/*/available-devices', (route) =>
		route.fulfill({ json: behind })
	);
	for (const path of ['pairing', 'hubs/*/pairing']) {
		await page.route(`**/api/v2/${path}`, async (route) => {
			posted.push(new URL(route.request().url()).pathname);
			if (refusal) return route.fulfill({ status: 422, json: refusal });
			ended = {};
			await route.fulfill({ status: 202, json: job() });
		});
	}
	await page.route('**/api/v2/jobs/job_pair', (route) => route.fulfill({ json: job() }));
	await page.route('**/api/v2/jobs/job_pair/cancel', async (route) => {
		posted.push('cancel');
		ended = { status: 'cancelled' };
		await route.fulfill({ json: job() });
	});
	const end = (how: Partial<Schemas['Job']>) => {
		ended = how;
		tell('job', 'job_pair');
	};
	return {
		change,
		posted,
		/** Somebody pressed the button. */
		press: (hub: Hub) => {
			hubs = [hub];
			end({ status: 'succeeded', result: { hub_id: hub.id } });
		},
		/** Somebody closed it on another page, which ends it for everybody. */
		stop: () => end({ status: 'cancelled' }),
		/** The address is refused with this reason, until it is called without one. */
		refuse: (msg?: string) => {
			const errors = [{ loc: ['body', 'address'], msg: msg!, type: 'value_error' }];
			const detail = 'One setting was refused.';
			refusal = msg ? { status: 422, title: 'Validation failed', detail, errors } : undefined;
		},
		fail: (detail: string) =>
			end({
				status: 'failed',
				problem: { status: 409, title: 'Needs pairing', detail, type: 'about:blank', instance: '/' }
			})
	};
}
