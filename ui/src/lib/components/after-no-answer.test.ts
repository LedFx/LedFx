// What a page does after LedFx didn't answer, and is back: the sentence goes, the rest stays right.
import { render, screen } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { createRawSnippet, tick } from 'svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import type { HubId } from '$lib/api/types';
import { connection } from '$lib/state/connection.svelte';
import CrashReportExample from './crash-report-example.svelte';
import FindPanel from './find-panel.svelte';
import PairDialog from './pair-dialog.svelte';
import { m } from '$lib/paraglide/messages.js';

const SENTENCE = 'LedFx doesn’t answer.';
const unanswered = () => Promise.reject(new ApiError(0, SENTENCE));
const api = vi.hoisted(() => ({ pair: vi.fn(), crashReportExample: vi.fn() }));
vi.mock('$lib/state/ledfx.svelte', () => ({ useLedFx: () => ({ api }) }));
beforeEach(() => vi.resetAllMocks());

async function isBack() {
	connection.times++;
	await tick();
}

test('a hub can still be asked again', async () => {
	api.pair.mockImplementation((_target, tell: (words: string) => void) => {
		tell('Press the button.');
		return unanswered();
	});
	const { component } = render(PairDialog);
	await component.pair('hub-1' as HubId);
	expect(await screen.findByRole('alert')).toHaveTextContent(SENTENCE);

	await isBack();
	expect(screen.queryByRole('alert')).toBeNull();
	await userEvent.click(screen.getByRole('button', { name: m.action_try_again() }));
	expect(api.pair).toHaveBeenCalledTimes(2);
});

test('a search that got no answer has not found nothing', async () => {
	render(FindPanel, {
		title: 'Find',
		about: 'Lights in your network',
		nothing: 'Nothing was found.',
		found: [],
		keyOf: String,
		search: unanswered,
		row: createRawSnippet(() => ({ render: () => '<li></li>' }))
	});
	await userEvent.click(screen.getByRole('button'));
	expect(await screen.findByRole('alert')).toHaveTextContent(SENTENCE);
	expect(screen.queryByText('Nothing was found.')).toBeNull();

	await isBack();
	expect(screen.queryByRole('alert')).toBeNull();
	expect(screen.queryByText('Nothing was found.')).toBeNull();
});

test('the example of a crash report is asked for once at a time', async () => {
	let refuse: (reason: ApiError) => void = () => {};
	api.crashReportExample.mockReturnValueOnce(new Promise((_, fail) => (refuse = fail)));
	api.crashReportExample.mockResolvedValue({ level: 'error' });
	const children = createRawSnippet(() => ({ render: () => '<span>what it holds</span>' }));
	render(CrashReportExample, { children });
	await userEvent.click(screen.getByRole('button'));

	// LedFx is back while the first request still waits.
	await isBack();
	expect(api.crashReportExample).toHaveBeenCalledTimes(1);
	refuse(new ApiError(0, SENTENCE));
	expect(await screen.findByRole('alert')).toHaveTextContent(SENTENCE);
	expect(api.crashReportExample).toHaveBeenCalledTimes(1);

	await isBack();
	expect(await screen.findByRole('region')).toHaveTextContent('"level": "error"');
	expect(api.crashReportExample).toHaveBeenCalledTimes(2);
});

test('an example of a crash report without content is not asked for in a loop', async () => {
	api.crashReportExample.mockResolvedValue(undefined);
	const children = createRawSnippet(() => ({ render: () => '<span>what it holds</span>' }));
	render(CrashReportExample, { children });
	await userEvent.click(screen.getByRole('button'));
	await new Promise((done) => setTimeout(done, 50));
	expect(api.crashReportExample).toHaveBeenCalledTimes(1);
});

test('the example of a crash report is asked for again', async () => {
	api.crashReportExample.mockImplementationOnce(unanswered);
	api.crashReportExample.mockResolvedValue({ level: 'error' });
	const children = createRawSnippet(() => ({ render: () => '<span>what it holds</span>' }));
	render(CrashReportExample, { children });
	await userEvent.click(screen.getByRole('button'));
	expect(await screen.findByRole('alert')).toHaveTextContent(SENTENCE);

	await isBack();
	expect(await screen.findByRole('region')).toHaveTextContent('"level": "error"');
	expect(screen.queryByRole('alert')).toBeNull();
	await isBack();
	expect(api.crashReportExample).toHaveBeenCalledTimes(2);
});
