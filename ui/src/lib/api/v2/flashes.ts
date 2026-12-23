// A colour over what the lights show, for a moment.
import { answer, v2 } from '../http';

const FADE_MS = 250;

/** White, on every light that is on. Gives its id. It ends by itself. */
export async function startFlash(hold_ms: number): Promise<string> {
	const body = { hold_ms, fade_ms: FADE_MS };
	return (await answer(v2.POST('/api/v2/flashes', { body }))).id;
}

/** Holds it for so long from now, or lets it fade out with 0. */
export async function holdFlash(flash_id: string, hold_ms: number): Promise<void> {
	const params = { path: { flash_id } };
	await answer(v2.PATCH('/api/v2/flashes/{flash_id}', { params, body: { hold_ms } }));
}
