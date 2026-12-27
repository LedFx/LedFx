import { beforeEach, expect, test, vi } from 'vitest';

const OK = new Response();
const refused = { error: { title: 'No', detail: 'Too low', message: { key: 'low', params: {} } } };
const german = { data: { messages: { low: 'Zu niedrig' } }, response: OK };

/** The module as a German page has it, and what asks LedFx for its sentences. */
async function page() {
	const { overwriteGetLocale } = await import('../paraglide/runtime.js');
	overwriteGetLocale(() => 'de' as never);
	const { answer, v2 } = await import('./http');
	const ask = vi.spyOn(v2, 'GET');
	const why = () =>
		answer(Promise.resolve({ ...refused, response: new Response(null, { status: 409 }) })).catch(
			({ message }: Error) => message
		);
	return { ask, why };
}
beforeEach(() => {
	vi.restoreAllMocks();
	vi.resetModules();
});

test('LedFx is asked once for its sentences', async () => {
	const { ask, why } = await page();
	ask.mockResolvedValue(german as never);
	expect([await why(), await why()]).toEqual(['Zu niedrig', 'Zu niedrig']);
	expect(ask).toHaveBeenCalledTimes(1);
});

test('a language that LedFx doesn’t have is asked for once', async () => {
	const { ask, why } = await page();
	ask.mockResolvedValue({ error: {}, response: new Response(null, { status: 404 }) } as never);
	expect([await why(), await why()]).toEqual(['Too low', 'Too low']);
	expect(ask).toHaveBeenCalledTimes(1);
});

test('after a failure it is in English, and the next answer asks again', async () => {
	const { ask, why } = await page();
	ask.mockResolvedValueOnce({ response: new Response(null, { status: 503 }) } as never);
	ask.mockRejectedValueOnce(new Error('offline'));
	ask.mockResolvedValueOnce(german as never);
	expect([await why(), await why(), await why()]).toEqual(['Too low', 'Too low', 'Zu niedrig']);
});

test('nothing waits for sentences that don’t come', async () => {
	const patience = new AbortController();
	vi.spyOn(AbortSignal, 'timeout').mockReturnValue(patience.signal);
	const { ask, why } = await page();
	ask.mockImplementationOnce(
		((_: string, { signal }: { signal: AbortSignal }) =>
			new Promise((_, fail) =>
				signal.addEventListener('abort', () => fail(new Error('too late')))
			)) as never
	);
	const first = why();
	await vi.waitFor(() => expect(ask).toHaveBeenCalled());
	patience.abort();
	expect(await first).toBe('Too low');
	ask.mockResolvedValueOnce(german as never);
	expect(await why()).toBe('Zu niedrig');
});
