import type { api as Api } from '$lib/api/client';
import { isGone } from '$lib/api/errors';

/** So long it stays without word from here, as when a phone loses its connection. */
const HOLD_MS = 2000;
const RENEW_MS = 1000;

/** Flashes the lights until the signal comes that the finger is off. */
export async function flashUntil(
	released: AbortSignal,
	{ startFlash, holdFlash }: Pick<typeof Api, 'startFlash' | 'holdFlash'>
): Promise<void> {
	let id = await startFlash(HOLD_MS);
	for (let isOver = false; !isOver;) {
		await renewalOr(released);
		isOver = released.aborted;
		try {
			await holdFlash(id, isOver ? 0 : HOLD_MS);
		} catch (error) {
			if (!isGone(error)) throw error;
			// The word came too late, and it has ended. The finger is still down, though.
			if (!isOver) id = await startFlash(HOLD_MS);
		}
	}
}

/** Resolves when it is time to renew it, or at once when the finger is off. */
const renewalOr = (released: AbortSignal) =>
	new Promise<void>((done) => {
		if (released.aborted) return done();
		const go = () => {
			clearTimeout(timer);
			released.removeEventListener('abort', go);
			done();
		};
		const timer = setTimeout(go, RENEW_MS);
		released.addEventListener('abort', go);
	});
