import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import type { Settings } from '$lib/api/types';
import { connection } from './connection.svelte';
import { Draft, PAUSE_MS } from './draft.svelte';
import { hasUnsaved, saved } from './unsaved';

/** A LedFx that answers when told to. */
function makeServer() {
	const requests: {
		changes: Settings;
		accept(): Promise<void>;
		refuse(error: Error): Promise<void>;
	}[] = [];
	const send = (changes: Settings) =>
		new Promise<void>((accept, refuse) => {
			const settle = async (action: () => void) => {
				action();
				await vi.advanceTimersByTimeAsync(PAUSE_MS);
			};
			requests.push({
				changes,
				accept: () => settle(accept),
				refuse: (error) => settle(() => refuse(error))
			});
		});
	return { requests, send };
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

test('shows an edit at once and the stored value again when LedFx has it', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('speed', 5);
	expect(draft.over({ speed: 1, blur: 2 })).toEqual({ speed: 5, blur: 2 });
	await requests[0]!.accept();
	expect(draft.over({ speed: 5, blur: 2 })).toEqual({ speed: 5, blur: 2 });
	expect(draft.over({ speed: 7 })).toEqual({ speed: 7 });
});

test('says when every edit has reached LedFx', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	const done = vi.fn();
	draft.set('speed', 1);
	draft.set('blur', 2);
	void draft.settled().then(done);
	await requests[0]!.accept();
	expect(done).not.toHaveBeenCalled();
	await requests[1]!.accept();
	expect(done).toHaveBeenCalled();
});

test('a reload waits for the last edit, and leaving asks nobody about it', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	const done = vi.fn();
	draft.set('speed', 1);
	draft.set('speed', 2);
	void saved().then(done);
	expect(hasUnsaved()).toBe(false);
	await requests[0]!.accept();
	expect(done).not.toHaveBeenCalled();
	await requests[1]!.refuse(new Error('No'));
	expect(done).toHaveBeenCalled();
});

test('merges what changes during a request into one next request', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('speed', 1);
	draft.set('speed', 2);
	draft.set('blur', 3);
	draft.set('speed', 4);
	expect(requests.map((r) => r.changes)).toEqual([{ speed: 1 }]);
	await requests[0]!.accept();
	expect(requests.map((r) => r.changes)).toEqual([{ speed: 1 }, { speed: 4, blur: 3 }]);
});

test('an answer to an older edit does not end a newer one', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('speed', 1);
	draft.set('speed', 9);
	await requests[0]!.accept();
	expect(draft.over({ speed: 1 })).toEqual({ speed: 9 });
});

test('a refused setting goes back and says why; the others go again', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('first', 0);
	draft.set('speed', 99);
	draft.set('blur', 3);
	await requests[0]!.accept();
	await requests[1]!.refuse(new ApiError(422, '1 invalid value(s)', { speed: 'Too fast' }));
	expect(draft.over({ speed: 1, blur: 0 })).toEqual({ speed: 1, blur: 3 });
	expect(draft.errors).toEqual({ speed: 'Too fast' });
	expect(requests[2]!.changes).toEqual({ blur: 3 });
	draft.set('speed', 2);
	expect(draft.errors).toEqual({});
});

test('a refusal that names no setting is shown at each, and nothing is tried again', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('speed', 2);
	await requests[0]!.refuse(new ApiError(0, "LedFx isn't responding."));
	expect(draft.errors).toEqual({ speed: "LedFx isn't responding." });
	expect(requests).toHaveLength(1);
});

test('a refusal is also told to whoever has no place to show it, with the value', async () => {
	const { requests, send } = makeServer();
	const told: unknown[] = [];
	const draft = new Draft(send, (key, value, reason) => told.push([key, value, reason]));
	draft.set('on', true);
	await requests[0]!.refuse(new ApiError(503, 'The device is offline.'));
	expect(told).toEqual([['on', true, 'The device is offline.']]);
	expect(draft.over({ on: false })).toEqual({ on: false });
});

test('that LedFx did not answer goes once it is back, and a refusal stays', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	draft.set('speed', 5);
	await requests[0]!.refuse(new ApiError(0, 'LedFx isn’t responding.'));
	draft.set('blur', -1);
	await requests[1]!.refuse(new ApiError(422, 'No', { blur: 'At least 0.' }));
	expect(draft.errors).toEqual({ speed: 'LedFx isn’t responding.', blur: 'At least 0.' });
	connection.times++;
	expect(draft.errors).toEqual({ blur: 'At least 0.' });
	expect(draft.past).toEqual({ speed: 'LedFx isn’t responding.' });
	draft.set('speed', 5);
	expect(draft.past).toEqual({});
	await requests[2]!.refuse(new ApiError(0, 'LedFx isn’t responding.'));
	expect(draft.errors).toHaveProperty('speed');

	// It was back before the request had failed: that isn't kept quiet. It goes with the next connection.
	draft.set('speed', 6);
	connection.times++;
	await requests[3]!.refuse(new ApiError(0, 'LedFx isn’t responding.'));
	expect(draft.errors).toHaveProperty('speed');
	connection.times++;
	expect(draft.errors).not.toHaveProperty('speed');
});

test('an edit can be waited for, also one that waits for another', async () => {
	const { requests, send } = makeServer();
	const draft = new Draft(send);
	const done = vi.fn();
	void draft.set('speed', 5);
	void draft.set('color', '#fff').then(done);
	await requests[0]!.accept();
	expect(done).not.toHaveBeenCalled();
	await requests[1]!.refuse(new Error('No'));
	expect(done).toHaveBeenCalled();
	expect(draft.errors).toEqual({ color: 'No' });
});
